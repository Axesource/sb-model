// book-recorder: the order book of every market side the card or the fast trigger has touched (the top 5 levels a
// side, every minute until its game starts) and every trade in those markets, kept for modelling resting-order
// fills. Paper research only: it never places an order and holds no trading keys. pg_cron calls it every minute
// (sbmodel/books.sql, which also has the watch list, book_watch).
//
// Files go to the private Storage bucket "books", outside the database, one JSON object a line, gzipped:
//   books/YYYY/MM/DD/HH/MM-SS.jsonl.gz {"t": ms, "token", "cid", "b": [[price, size] x5, best first], "a": [...],
//                                       "tick", "min", "last", "hash"}
//   trades/YYYY/MM/DD/HH/MM-SS.jsonl.gz {"t": s, "cid", "token", "side", "price", "size", "outcome", "idx", "tx",
//                                       "wallet"} (the Data API's v2 trades, taker rows: side is the taker's; every
//                                       market polled each minute, 20 to a call)
// Each hour's minute files are then re-packed into books/YYYY/MM/DD/HH.jsonl.gz and trades/YYYY/MM/DD/HH.jsonl.gz,
// one gzip stream with each token's (or market's) lines together in time order, which packs far tighter than the
// minute files, and the minute files deleted, so a day is at most 48 files. All times are UTC.
import postgres from "npm:postgres@3.4.5";

const CLOB = Deno.env.get("BOOK_CLOB_URL") ?? "https://clob.polymarket.com"; // overridable for a local test
const DATA = Deno.env.get("BOOK_DATA_URL") ?? "https://data-api.polymarket.com";
const BUCKET = "books";
const LEVELS = 5;
const TRADE_BATCH = 20; // condition ids a trades call takes
const MAX_TRADE_PAGES = 5; // pages of 1000 a batch a minute
const OVERLAP = 180; // re-read the last 3 minutes of a market's trades: a trade can reach the feed late
const UA = { "User-Agent": "sb-model-book-recorder/0.1" };
const SUPABASE_URL = Deno.env.get("SUPABASE_URL") ?? "";
const SERVICE_KEY = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY") ?? "";

const sql = postgres(Deno.env.get("SUPABASE_DB_URL")!, {
  prepare: false,
  max: 2,
  idle_timeout: 20,
  connect_timeout: 15,
});

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

async function getJSON(url: string, init: RequestInit = {}, tries = 3): Promise<any> {
  let last: unknown = null;
  for (let i = 0; i < tries; i++) {
    try {
      const r = await fetch(url, { ...init, headers: { ...UA, ...(init.headers ?? {}) }, signal: AbortSignal.timeout(20000) });
      if (r.status === 429 || r.status >= 500) {
        last = new Error(`${r.status} ${url.split("?")[0]}`);
        await sleep(500 * 2 ** i);
        continue;
      }
      if (!r.ok) throw new Error(`${r.status} ${url.split("?")[0]}: ${(await r.text()).slice(0, 200)}`);
      return await r.json();
    } catch (e) {
      last = e;
      await sleep(500 * 2 ** i);
    }
  }
  throw last ?? new Error("gave up " + url.split("?")[0]);
}

async function pool<T>(items: T[], n: number, fn: (x: T) => Promise<void>) {
  let i = 0;
  await Promise.all(Array.from({ length: Math.min(n, items.length) }, async () => {
    while (i < items.length) await fn(items[i++]);
  }));
}

async function gzip(text: string): Promise<Uint8Array> {
  const stream = new Blob([text]).stream().pipeThrough(new CompressionStream("gzip"));
  return new Uint8Array(await new Response(stream).arrayBuffer());
}

async function gunzip(data: Uint8Array): Promise<string> {
  const stream = new Blob([data]).stream().pipeThrough(new DecompressionStream("gzip"));
  return await new Response(stream).text();
}

// ---- Storage (REST, with the project's service key) ---------------------------------------------------------
const auth = () => ({ Authorization: `Bearer ${SERVICE_KEY}`, apikey: SERVICE_KEY });

async function put(path: string, body: Uint8Array) {
  const r = await fetch(`${SUPABASE_URL}/storage/v1/object/${BUCKET}/${path}`, {
    method: "POST",
    headers: { ...auth(), "Content-Type": "application/gzip", "x-upsert": "true" },
    body,
  });
  if (!r.ok) throw new Error(`storage put ${path}: ${r.status} ${(await r.text()).slice(0, 200)}`);
}

async function list(prefix: string): Promise<string[]> {
  const out: string[] = [];
  for (let offset = 0; ; offset += 1000) {
    const r = await fetch(`${SUPABASE_URL}/storage/v1/object/list/${BUCKET}`, {
      method: "POST",
      headers: { ...auth(), "Content-Type": "application/json" },
      body: JSON.stringify({ prefix, limit: 1000, offset, sortBy: { column: "name", order: "asc" } }),
    });
    if (!r.ok) throw new Error(`storage list ${prefix}: ${r.status} ${(await r.text()).slice(0, 200)}`);
    const rows = await r.json();
    for (const x of rows) if (x.id) out.push(x.name); // files only (folders have no id)
    if (rows.length < 1000) return out;
  }
}

async function get(path: string): Promise<Uint8Array> {
  const r = await fetch(`${SUPABASE_URL}/storage/v1/object/${BUCKET}/${path}`, { headers: auth() });
  if (!r.ok) throw new Error(`storage get ${path}: ${r.status}`);
  return new Uint8Array(await r.arrayBuffer());
}

async function remove(paths: string[]) {
  for (let i = 0; i < paths.length; i += 500) {
    const r = await fetch(`${SUPABASE_URL}/storage/v1/object/${BUCKET}`, {
      method: "DELETE",
      headers: { ...auth(), "Content-Type": "application/json" },
      body: JSON.stringify({ prefixes: paths.slice(i, i + 500) }),
    });
    if (!r.ok) throw new Error(`storage remove: ${r.status} ${(await r.text()).slice(0, 200)}`);
  }
}

const pad = (n: number) => String(n).padStart(2, "0");
function hourDir(d: Date): string {
  return `${d.getUTCFullYear()}/${pad(d.getUTCMonth() + 1)}/${pad(d.getUTCDate())}/${pad(d.getUTCHours())}`;
}

// ---- Books -----------------------------------------------------------------------------------------------
type Level = [number, number];
function top(levels: any[], best: "high" | "low"): Level[] {
  const xs: Level[] = (levels ?? []).map((l: any) => [Number(l.price), Number(l.size)] as Level)
    .filter(([p, s]) => Number.isFinite(p) && Number.isFinite(s));
  xs.sort((a, b) => (best === "high" ? b[0] - a[0] : a[0] - b[0]));
  return xs.slice(0, LEVELS);
}

function bookLine(b: any, nowMs: number): string | null {
  const token = String(b?.asset_id ?? "");
  if (!token) return null;
  const t = Number(b.timestamp);
  return JSON.stringify({
    t: Number.isFinite(t) && t > 0 ? t : nowMs,
    token,
    cid: b.market ?? null,
    b: top(b.bids, "high"),
    a: top(b.asks, "low"),
    tick: b.tick_size != null ? Number(b.tick_size) : null,
    min: b.min_order_size != null ? Number(b.min_order_size) : null,
    last: b.last_trade_price != null ? Number(b.last_trade_price) : null,
    hash: b.hash ?? null,
  });
}

async function books(tokens: string[], nowMs: number): Promise<{ lines: string[]; errors: number }> {
  const lines: string[] = [];
  let errors = 0;
  const missing = new Set(tokens);
  for (let i = 0; i < tokens.length; i += 100) {
    const chunk = tokens.slice(i, i + 100);
    try {
      const res = await getJSON(`${CLOB}/books`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(chunk.map((token_id) => ({ token_id }))),
      }, 2);
      for (const b of Array.isArray(res) ? res : []) {
        const line = bookLine(b, nowMs);
        if (line) {
          lines.push(line);
          missing.delete(String(b.asset_id));
        }
      }
    } catch (_) {
      errors++;
    }
  }
  // One at a time for any the batch call didn't return.
  await pool([...missing], 6, async (token) => {
    try {
      const line = bookLine(await getJSON(`${CLOB}/book?token_id=${token}&_=${Math.floor(nowMs / 1000)}`, {}, 2), nowMs);
      if (line) lines.push(line);
    } catch (_) {
      errors++;
    }
  });
  return { lines, errors };
}

// ---- Trades ----------------------------------------------------------------------------------------------
// GET /v2/trades?condition=<up to 20 ids>: taker rows by default (one a taker order), newest first, cursor pages
// (limit applies to the first page only). The feed takes no time filter for markets, so each poll reads back to
// the newest trade the last poll saw (less the overlap, for trades that reach the feed late) and drops the ones it
// already kept. Its CDN caches each URL for 5 minutes (cache-control max-age=300), so every poll adds its own time
// to the URL; and a market's mark only moves to the newest trade the feed showed, so a stale page loses nothing.
function tradeKey(x: any): string {
  return [x.transaction_hash, x.token_id, x.side, x.size, x.price, x.timestamp].join("|");
}

type Cursor = { seen: number | null; last: number | null; keys: Set<string> };
type Stats = Record<string, unknown>;
const inc = (stats: Stats, k: string, n = 1) => (stats[k] = Number(stats[k] ?? 0) + n);

async function tradeBatch(cids: string[], cur: Map<string, Cursor>, stats: Stats, bust: number) {
  const fresh: any[] = [];
  let high = 0; // the newest trade the feed shows for this batch
  const seen = cids.map((c) => cur.get(c)!.seen).filter((x): x is number => x !== null);
  // Read back to the earliest mark in the batch; a batch of markets never seen before reads one page.
  const stop = seen.length ? Math.min(...seen) - OVERLAP : null;
  let cursor: string | null = null;
  for (let page = 0; page < MAX_TRADE_PAGES; page++) {
    const body = await getJSON(`${DATA}/v2/trades?condition=${cids.join(",")}&limit=1000&_=${bust}` +
      (cursor ? `&cursor=${encodeURIComponent(cursor)}` : ""), {}, 2);
    const rows: any[] = body?.data ?? [];
    inc(stats, "trade_pages");
    if (rows.length > 1 && Number(rows[0].timestamp) < Number(rows[rows.length - 1].timestamp)) {
      inc(stats, "trade_pages_oldest_first"); // the feed is read as newest first: this would say otherwise
    }
    let older = false;
    for (const x of rows) {
      const ts = Number(x.timestamp);
      const c = cur.get(String(x.condition_id ?? ""));
      if (!Number.isFinite(ts) || !c) continue;
      high = Math.max(high, ts);
      if (stop !== null && ts < stop) older = true;
      if (c.seen !== null && ts < c.seen - OVERLAP) continue;
      const k = tradeKey(x);
      if (c.keys.has(k)) continue;
      c.keys.add(k);
      c.last = Math.max(c.last ?? 0, ts);
      fresh.push(x);
    }
    const pg = body?.pagination ?? {};
    cursor = pg.next_cursor ?? null;
    if (stop === null || older || !pg.has_more || !cursor || !rows.length) return { fresh, high };
  }
  inc(stats, "trade_batches_cut");
  return { fresh, high };
}

async function trades(cids: string[], stats: Stats): Promise<string[]> {
  const lines: string[] = [];
  const pollStart = Math.floor(Date.now() / 1000);
  const cur = new Map<string, Cursor>(cids.map((c) => [c, { seen: null, last: null, keys: new Set<string>() }]));
  const rows = await sql`
    SELECT condition_id, seen_until, last_ts, coalesce(recent_keys, '{}') AS recent_keys FROM book_trade_cursor
    WHERE condition_id IN (SELECT jsonb_array_elements_text(${sql.json(cids)}::jsonb))`;
  for (const r of rows as any[]) {
    cur.set(r.condition_id, {
      seen: r.seen_until === null ? null : Number(r.seen_until),
      last: r.last_ts === null ? null : Number(r.last_ts),
      keys: new Set(r.recent_keys as string[]),
    });
  }
  const sorted = [...cids].sort();
  const batches: string[][] = [];
  for (let i = 0; i < sorted.length; i += TRADE_BATCH) batches.push(sorted.slice(i, i + TRADE_BATCH));
  const done: string[] = [];
  await pool(batches, 4, async (batch) => {
    try {
      const { fresh, high } = await tradeBatch(batch, cur, stats, pollStart);
      // Every market in the batch is read up to the newest trade the feed showed (a quiet batch keeps its marks).
      if (high > 0) for (const cid of batch) cur.get(cid)!.seen = Math.max(cur.get(cid)!.seen ?? 0, high);
      for (const x of fresh) {
        lines.push(JSON.stringify({
          t: Number(x.timestamp), cid: x.condition_id ?? null, token: x.token_id ?? null, side: x.side ?? null,
          price: x.price != null ? Number(x.price) : null, size: x.size != null ? Number(x.size) : null,
          outcome: x.outcome ?? null, idx: x.outcome_index ?? null, tx: x.transaction_hash ?? null,
          wallet: x.proxy_wallet ?? null,
        }));
      }
      done.push(...batch);
    } catch (e) {
      inc(stats, "trade_errors");
      stats.trade_error = String(e).slice(0, 200);
    }
  });
  // Each polled market: its mark, and the keys a later poll could read again.
  const upd = done.map((cid) => {
    const c = cur.get(cid)!;
    const keys = c.seen === null ? [] : [...c.keys].filter((k) => Number(k.split("|").pop()) >= c.seen! - OVERLAP);
    return { cid, seen_until: c.seen, last_ts: c.last, keys };
  });
  if (upd.length) {
    await sql`
      INSERT INTO book_trade_cursor (condition_id, seen_until, last_ts, recent_keys, polled_at)
      SELECT r.cid, r.seen_until, r.last_ts, ARRAY(SELECT jsonb_array_elements_text(r.keys)), now()
      FROM jsonb_to_recordset(${sql.json(upd as any)}::jsonb) AS r(cid text, seen_until bigint, last_ts bigint, keys jsonb)
      ON CONFLICT (condition_id) DO UPDATE
      SET seen_until = EXCLUDED.seen_until, last_ts = EXCLUDED.last_ts, recent_keys = EXCLUDED.recent_keys,
          polled_at = EXCLUDED.polled_at`;
  }
  stats.trade_markets = done.length;
  return lines;
}

// ---- Hourly re-pack ----------------------------------------------------------------------------------------
// Book lines sort by token then time, trade lines by market then time: a token's minute-to-minute books are
// nearly the same, so one stream with them side by side packs several times tighter than the minute files.
function sortKey(kind: string, line: string): string {
  try {
    const x = JSON.parse(line);
    const id = kind === "books" ? x.token : x.cid;
    return `${id ?? ""}|${String(Math.round(Number(x.t) || 0)).padStart(15, "0")}`;
  } catch (_) {
    return `~|${line}`;
  }
}

async function compact(now: Date): Promise<number> {
  let joined = 0;
  for (const back of [1, 2, 3]) {
    const dir = hourDir(new Date(now.getTime() - back * 3600_000));
    for (const kind of ["books", "trades"]) {
      const names = (await list(`${kind}/${dir}/`)).filter((n) => /^\d\d-\d\d\.jsonl\.gz$/.test(n)).sort();
      if (!names.length) continue;
      const texts = await Promise.all(names.map(async (n) => gunzip(await get(`${kind}/${dir}/${n}`))));
      const hourly = `${kind}/${dir}.jsonl.gz`;
      // An hourly file already there (a re-pack cut short before its deletes): its lines go in too.
      try {
        texts.push(await gunzip(await get(hourly)));
      } catch (_) { /* none yet */ }
      const lines = [...new Set(texts.flatMap((t) => t.split("\n")).filter((l) => l.length > 0))];
      const keyed = lines.map((l) => [sortKey(kind, l), l] as [string, string]);
      keyed.sort((a, b) => (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0));
      await put(hourly, await gzip(keyed.map((k) => k[1]).join("\n") + "\n"));
      await remove(names.map((n) => `${kind}/${dir}/${n}`));
      joined += names.length;
    }
  }
  return joined;
}

async function tick(forceCompact = false) {
  const t0 = Date.now();
  const now = new Date();
  const stats: Stats = {};
  const watch = await sql`SELECT token_id, condition_id FROM book_watch`;
  const tokens = [...new Set((watch as any[]).map((w) => String(w.token_id)))];
  const cids = [...new Set((watch as any[]).map((w) => String(w.condition_id)))];
  stats.tokens = tokens.length;
  const dir = hourDir(now);
  const minute = `${pad(now.getUTCMinutes())}-${pad(now.getUTCSeconds())}`; // a second run in one minute keeps its own file
  let bytes = 0;
  if (tokens.length) {
    const b = await books(tokens, now.getTime());
    stats.books = b.lines.length;
    stats.book_errors = b.errors;
    if (b.lines.length) {
      const gz = await gzip(b.lines.join("\n") + "\n");
      await put(`books/${dir}/${minute}.jsonl.gz`, gz);
      bytes += gz.length;
    }
    const t = await trades(cids, stats);
    stats.trades = t.length;
    if (t.length) {
      const gz = await gzip(t.join("\n") + "\n");
      await put(`trades/${dir}/${minute}.jsonl.gz`, gz);
      bytes += gz.length;
    }
  }
  if (forceCompact || (now.getUTCMinutes() >= 3 && now.getUTCMinutes() < 10)) stats.joined = await compact(now);
  stats.bytes = bytes;
  stats.ms = Date.now() - t0;
  await sql`INSERT INTO book_runs (tokens, books, trades, bytes, ms, detail)
            VALUES (${tokens.length}, ${Number(stats.books ?? 0)}, ${Number(stats.trades ?? 0)}, ${bytes},
                    ${Number(stats.ms)}, ${sql.json(stats as any)})`;
  if (now.getUTCMinutes() === 30) {
    await sql`DELETE FROM book_runs WHERE ran_at < now() - interval '7 days'`;
    await sql`DELETE FROM book_trade_cursor WHERE polled_at < now() - interval '3 days'`;
  }
  return stats;
}

Deno.serve(async (req) => {
  // pg_cron sends the key it keeps in Vault; nobody else can start a run.
  const key = req.headers.get("x-recorder-key") ?? "";
  const ok = await sql`SELECT 1 FROM vault.decrypted_secrets WHERE name = 'book_recorder_key' AND decrypted_secret = ${key}`;
  if (!key || !ok.length) return new Response("unauthorized", { status: 401 });
  if (!SUPABASE_URL || !SERVICE_KEY) return new Response("no storage key", { status: 500 });
  // {"compact": true} re-packs the last 3 hours' minute files now (they are otherwise re-packed at minutes 3 to 9).
  const body = await req.json().catch(() => ({}));
  try {
    const res = await tick(body?.compact === true);
    return new Response(JSON.stringify(res), { headers: { "Content-Type": "application/json" } });
  } catch (e) {
    const msg = String(e).slice(0, 500);
    await sql`INSERT INTO book_runs (tokens, books, trades, bytes, ms, detail) VALUES (0, 0, 0, 0, 0, ${sql.json({ error: msg })})`;
    return new Response(JSON.stringify({ error: msg }), { status: 500, headers: { "Content-Type": "application/json" } });
  }
});
