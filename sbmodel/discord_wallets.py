"""The wallets page (tails, fades, neutrals and holds) as one Discord post (Hasan, Dec 26: "Can you upload this artifact
into discord"): python -m sbmodel discordtest --page.

The page itself reads the database through its owner's connector, so it can't run in Discord. The post is a snapshot: the
counts and the top of each list as text, a picture of the page, and the page as one HTML file with its data inside, which
works for anyone who opens it. It goes to the track record's channel (DISCORD_RECORD_WEBHOOK_URL). Nothing here prints
the webhook's address or a wallet: this repository's run logs are public. It is posted by hand, never by a scheduled run.
"""
from __future__ import annotations

import hashlib
import json
import logging
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import httpx

from .discord import URL_SHAPE, _plain
from .discord_record import SECRET, _signed, _url

log = logging.getLogger(__name__)

PAGE_URL = "https://claude.ai/artifact/8XZ3d97GJ6vpUctrpFGLd6"
D3_URL = "https://cdn.jsdelivr.net/npm/d3@7.9.2/dist/d3.min.js"
D3_SHA256 = "912111098ea99503a6f4967361d2bbdc9dbf58cf9c678c8e27e5b02d1a07f0c1"
LISTS = [("tail", "Tails", "best rating first", 15, 0x2A6FDB), ("fade", "Fades", "worst rating first", 15, 0xC0322B),
         ("neutral", "Neutrals", "best rating first", 10, 0x95A5A6), ("hold", "Holds", "best rating first", 10, 0xC98A00)]

# The page's own query, for every grade at once.
ROWS_SQL = """
WITH d AS (SELECT max(day) AS day FROM scores),
p AS (SELECT max(day) AS day FROM scores WHERE day < (SELECT day FROM d)),
s AS (
  SELECT s.*, row_number() OVER (PARTITION BY role ORDER BY CASE WHEN role = 'fade' THEN rating ELSE -rating END,
                                                            wallet) AS rank
  FROM scores s WHERE day = (SELECT day FROM d) AND role IN ('tail', 'light_tail', 'fade', 'neutral')
),
b AS (SELECT wallet_id, max(last_at) AS last_at FROM picks GROUP BY 1)
SELECT s.wallet, left(coalesce(src.name, ''), 28) AS name, CASE s.role WHEN 'light_tail' THEN 'hold' ELSE s.role END AS role,
       s.rank::int AS rank, round(s.rating, 2)::float8 AS rating, round(s.lag_clv, 2)::float8 AS clv,
       round(1.96 * s.lag_clv_se, 2)::float8 AS luck, round(100 * s.roi, 1)::float8 AS roi, round(s.pnl)::float8 AS pnl,
       s.n_settled AS settled, s.wins, s.losses, round(s.median_stake)::float8 AS usual,
       round(src.lb_pnl::numeric)::float8 AS life, b.last_at AS last,
       CASE pr.role WHEN 'light_tail' THEN 'hold' ELSE pr.role END AS before,
       (SELECT string_agg(k, ' ' ORDER BY n DESC, k) FROM (
          SELECT key AS k, (value ->> 'n')::int AS n FROM jsonb_each(s.by_sport) ORDER BY 2 DESC, 1 LIMIT 3) x) AS sports,
       s.day::text AS day
FROM s JOIN sources src USING (wallet)
LEFT JOIN b ON b.wallet_id = src.id
LEFT JOIN scores pr ON pr.wallet = s.wallet AND pr.day = (SELECT day FROM p)
     AND pr.role IN ('tail', 'light_tail', 'fade', 'neutral')
ORDER BY s.role, s.rank
"""

# What the artifact's host gives the page: its colours and the small `dash` object, here over the rows in the file.
STYLE = """
:root{color-scheme:light dark;--color-fg:light-dark(#181818,#eee);--color-fg-muted:light-dark(#626262,#a5a5a5);
--color-bg:light-dark(#fff,#161616);--color-panel:light-dark(#fafafa,#202020);--color-border-line:light-dark(#ddd,#383838);
--color-bad:light-dark(#c0322b,#ef7068);--color-warn:light-dark(#c98a00,#e0a92e);--font-anthropic-serif:Georgia,serif;
--font-anthropic-sans:system-ui,Arial,sans-serif;--cds-font-size-heading:19px;--cds-font-size-caption:12px;
--cds-font-weight-medium:600;--cds-gap-xl:28px;--cds-gap-md:12px;--cds-pad-lg:16px;--cds-pad-md:12px;--cds-radius:10px;
--cds-chart-muted:light-dark(#999,#888);--cds-chart-grid:light-dark(#eee,#2c2c2c);--cds-chart-reference:#888;
--cds-text-secondary:light-dark(#555,#b5b5b5);--cds-surface-popover:light-dark(#fff,#262626);
--cds-border:light-dark(#ccc,#444);--cds-shadow-popover:0 4px 14px #0003}
body{margin:0;padding:20px;background:var(--color-bg)}body>.wb{max-width:1240px;margin:auto}
.dash-select{font:inherit;color:inherit;background-color:var(--color-panel);border:1px solid var(--color-border-line);
border-radius:10px;padding:0 10px}
"""
SHIM = """
const D = {}, DR = {}, ON = [], ROWS = __ROWS__;
window.dash = {colors: ['light-dark(#2a6fdb,#6ea3f5)'], setLink() {}, onData(f) { ON.push(f); }, loader() {},
  data: (i) => D[i], calc(i, o) { D[i] = {status: 'ok', data: i === 'board' ? ROWS : o.fn(...o.inputs.map((k) => D[k].data))}; },
  draw(n, f) { if (f) DR[n] = f; document.querySelectorAll('[data-draw="' + n + '"]').forEach((e) => DR[n](e)); }};
"""


def page(rows: list[dict], d3: str, now: datetime) -> str:
    """The page as one file that needs nothing else."""
    body = Path(__file__).with_name("wallets_page.html").read_text()
    note = f'<p class="wb-mut">Snapshot taken {now:%b} {now.day}, {now:%Y at %H:%M} UTC. It doesn\'t update.</p>'
    assert body.count("</header>") == 1
    body = body.replace("</header>", note + "</header>")
    data = json.dumps(rows, separators=(",", ":")).replace("<", "\\u003c")
    return ('<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" '
            'content="width=device-width,initial-scale=1"><title>Tails, fades and neutrals</title>'
            f"<style>{STYLE}</style><script>{d3}</script><script>{SHIM.replace('__ROWS__', data)}</script></head><body>"
            f"{body}<script>ON.forEach((f) => f()); let W = innerWidth; addEventListener('resize', () => "
            "{ if (innerWidth !== W) { W = innerWidth; dash.draw('map'); } });</script></body></html>")


def picture(html: Path, out: Path) -> bytes:
    """The top of the page as a PNG, with the Chrome that GitHub's machines have."""
    chrome = next((c for c in ("google-chrome", "chromium", "/opt/pw-browsers/chromium") if shutil.which(c)), None)
    if not chrome:
        raise RuntimeError("no Chrome here to take the picture with")
    subprocess.run([chrome, "--headless=new", "--no-sandbox", "--hide-scrollbars", "--force-device-scale-factor=2",
                    "--window-size=1100,1500", "--virtual-time-budget=5000", f"--user-data-dir={out.parent / 'chrome'}",
                    f"--screenshot={out}", html.as_uri()], check=True, timeout=120, capture_output=True)
    return out.read_bytes()


def _usd(v: float) -> str:
    return f"{'−' if v < 0 else ''}${abs(v):,.0f}"


def _name(w: dict) -> str:
    n = w["name"]
    return f"{w['wallet'][:6]}…{w['wallet'][-4:]}" if not n or n.lower().startswith("0x") and len(n) > 12 else _plain(n)


def message(rows: list[dict]) -> dict:
    n = {role: sum(r["role"] == role for r in rows) for role, *_ in LISTS}
    counts = f"{n['tail']:,} tails, {n['fade']:,} fades, {n['neutral']:,} neutrals and {n['hold']:,} holds"
    embeds = [{"title": "Tails, fades and neutrals", "url": PAGE_URL, "color": 0x2A6FDB,
               "description": f"**{counts}**, as of the {rows[0]['day']} scoring.\nThe full lists are in the attached "
                              "page: download it and open it in a browser. The live page opens only for its owner.",
               "image": {"url": "attachment://wallets.png"}}]
    for role, label, order, top, color in LISTS:
        some = [r for r in rows if r["role"] == role][:top]
        if some:
            embeds.append({"title": f"{label}: top {len(some)} of {n[role]:,}, {order}", "color": color,
                           "description": "\n".join(
                               f"{r['rank']}. **{_name(r)}** CLV {_signed(r['clv'], 2, '¢')}, ROI "
                               f"{_signed(r['roi'] or 0, 1, '%')}, {_usd(r['pnl'])}" for r in some)})
    embeds[-1]["footer"] = {"text": "Last 90 days. CLV is cents a share against the closing price."}
    return {"username": "SB Model", "allowed_mentions": {"parse": []}, "content": f"Wallet lists: {counts}",
            "embeds": embeds}


def build(rows: list[dict], d3: str, folder: Path) -> tuple[dict, bytes, bytes]:
    html = folder / "tails-fades-neutrals.html"
    html.write_text(page(rows, d3, datetime.now(timezone.utc)))
    return message(rows), html.read_bytes(), picture(html, folder / "wallets.png")


def send(conn, url: str | None = None) -> str:
    url = _url(url)
    if not url:
        return f"no {SECRET} secret: nothing sent"
    if not URL_SHAPE.fullmatch(url):
        return f"{SECRET} isn't a Discord webhook address: nothing sent"
    rows = [dict(r) for r in conn.execute(ROWS_SQL).fetchall()]
    conn.commit()
    if not rows:
        return "no graded wallets: nothing sent"
    got = httpx.get(D3_URL, timeout=30, follow_redirects=True).raise_for_status().content
    if hashlib.sha256(got).hexdigest() != D3_SHA256:
        raise RuntimeError("the chart library isn't the expected file: nothing sent")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        body, html, png = build(rows, got.decode(), Path(tmp))
    try:
        # One try only: a repeat after an unclear answer could post twice.
        r = httpx.post(url, params={"wait": "true"}, data={"payload_json": json.dumps(body)}, timeout=60,
                       files={"files[0]": ("wallets.png", png, "image/png"),
                              "files[1]": ("tails-fades-neutrals.html", html, "text/html")})
    except httpx.HTTPError as e:
        raise RuntimeError(f"no answer from Discord ({type(e).__name__}): look in the channel before trying again") from None
    if r.status_code >= 300:
        raise RuntimeError(f"Discord answered {r.status_code}: {r.text.replace(url, '[webhook]')[:300]}")
    m = r.json()
    return (f"wallets page sent: {body['content']}; Discord shows {len(m.get('embeds', []))} embeds and "
            f"{len(m.get('attachments', []))} files besides the picture")
