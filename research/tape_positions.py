"""The sports tape's missing exchange: fills on Polymarket's Protocol V2 exchange (0xe3333...).

New markets have moved there since November 2, 2026. research/tape.py reads only the two older exchanges, so its tape
thins out from December 4 and is all but empty from December 18, although its catalogue has the new markets' tokens.
The new exchange emits the same OrderFilled event with the same layout (its token ids are position ids).

`python -m research.tape_positions --shard i --of n` (the backtest workflow, job.txt "tape_positions 6") splits the
blocks from November 23 to the chain's head into n slices, so they can be read side by side. From LEGACY_FROM on it reads
the older exchanges too, so that the tape is complete up to the head. Files go to the `tape` release beside the others:
`pfills-<from>-<to>.csv.gz`, in tape.py's columns with `ex` p for the new exchange, and `pstate-<shard>-<of>.json`,
the slice left to read (a repeated run carries on). A fill read twice has the same block and log_index.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import time

from . import tape as T
from .common import emit
from .release import Release

POSITIONS = "0xe3333700ca9d93003f00f0f71f8515005f6c00aa"
FIRST_BLOCK = 97_750_000       # November 23, 2026: nothing in the catalogue traded there before (read on Dec 25)
LEGACY_FROM = 99_469_992       # where research/tape.py had read to on December 22
PART_BLOCKS = 25_000


async def read(rel, tid_of: dict[str, int], shard: int, of: int, deadline: float) -> dict:
    import hypersync
    from hypersync import BlockField, ClientConfig, FieldSelection, LogField, LogSelection, Query

    client = hypersync.HypersyncClient(ClientConfig(url=T.HYPERSYNC_URL, api_token=os.environ["HYPERSYNC_API"],
                                                    max_num_retries=12))
    fields = FieldSelection(block=[BlockField.NUMBER, BlockField.TIMESTAMP],
                            log=[LogField.BLOCK_NUMBER, LogField.LOG_INDEX, LogField.ADDRESS, LogField.TOPIC0,
                                 LogField.TOPIC1, LogField.TOPIC2, LogField.TOPIC3, LogField.DATA])
    name = f"pstate-{shard}-{of}.json"
    assets = rel.assets()
    if name in assets:
        state = json.loads(rel.download(assets[name], T.WORK / name).read_text())
    else:
        head = await client.get_height() - T.CONFIRMATIONS
        step = (head - FIRST_BLOCK) // of + 1
        state = {"next": FIRST_BLOCK + shard * step, "end": min(FIRST_BLOCK + (shard + 1) * step, head)}
    stats = {"shard": shard, "logs": 0, "kept": 0, "unknown": 0, "calls": 0, **state}
    t0 = time.time()
    b, end = state["next"], state["end"]
    while b < end and time.time() < deadline:
        start, rows = b, []
        stop = min(start - start % PART_BLOCKS + PART_BLOCKS, end)
        if start < LEGACY_FROM:
            stop = min(stop, LEGACY_FROM)
        address = [POSITIONS] + (list(T.EXCHANGES.values()) if start >= LEGACY_FROM else [])
        while b < stop and time.time() < deadline:
            res = await client.get(Query(from_block=b, to_block=stop, field_selection=fields,
                                         logs=[LogSelection(address=address, topics=[[T.ORDER_FILLED]])]))
            ts = {T._int(x.number): T._int(x.timestamp) for x in res.data.blocks}
            for lg in res.data.logs:
                topics = [t for t in lg.topics if t]
                if len(topics) < 4:
                    continue
                stats["logs"] += 1
                f = T.decode_fill(topics, lg.data, lg.address)
                tid = tid_of.get(f["token"])
                if tid is None:                # another market, or a combo
                    stats["unknown"] += 1
                    continue
                bn = T._int(lg.block_number)
                ex = "p" if lg.address.lower() == POSITIONS else f["ex"]
                rows.append((ts.get(bn), bn, T._int(lg.log_index), ex, f["wallet"], f["role"], f["side"], tid,
                             round(f["usdc"], 6), round(f["shares"], 6), round(f["fee"], 6)))
            nb = T._int(res.next_block)
            if nb <= b:
                raise RuntimeError(f"no progress at block {b}")
            b = nb
            stats["calls"] += 1
            if stats["calls"] % 50 == 0:
                emit("PTAPE_PROGRESS", {**stats, "block": b, "minutes": round((time.time() - t0) / 60, 1)})
        part = f"pfills-{start:09d}-{b:09d}.csv.gz"
        stats["kept"] += T.write_csv_gz(T.WORK / part, T.FILL_COLS, rows)
        state["next"] = b
        (T.WORK / name).write_text(json.dumps(state))
        rel.upload(T.WORK / part)
        rel.upload(T.WORK / name)
        (T.WORK / part).unlink()
        emit("PTAPE_PART", {**stats, "file": part, "block": b, "minutes": round((time.time() - t0) / 60, 1)})
    return {**stats, "block": b, "done": b >= end}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--shard", type=int, default=0)
    ap.add_argument("--of", type=int, default=1)
    ap.add_argument("--minutes", type=float, default=float(os.environ.get("TAPE_MINUTES", 270)))
    a = ap.parse_args()
    t0 = time.time()
    T.WORK.mkdir(parents=True, exist_ok=True)
    rel = Release("tape", "Sports tape", "")
    cat = T.read_csv_gz(rel.download(rel.assets()["catalogue.csv.gz"], T.WORK / "catalogue.csv.gz"))
    tid_of = {r["token"]: int(r["tid"]) for r in cat}
    emit("PTAPE_DONE", asyncio.run(read(rel, tid_of, a.shard, a.of, t0 + a.minutes * 60)))


if __name__ == "__main__":
    main()
