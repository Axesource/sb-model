"""Review wallets sent by hand (Hasan, Dec 15): python -m sbmodel review --wallet <address, profile link or @name>

Each wallet is added to the tracker for good (discovered_via 'manual': the automatic cleanup leaves it alone
unless it turns out to be a bot whose trades are too many to read), its all-time sports record is looked up on
Polymarket's profit board (at any rank, not only the top 1,000 the nightly reads), its last 90 days of trades
are read, the games it bet get their price histories, and it is scored like every other wallet. The score goes
into the latest scores day, so a wallet that is a tail counts on the card, the leaderboard and the fast trigger
straight away, not only after the next nightly.

Each input ends as one "REVIEW {...}" line: the verdict (tail, hold, fade, neutral, too few bets, bot or hedger,
bot, no bets, not read yet, not found) with the numbers behind it.

Candidates from the research tape (research/tape_board.py, Dec 15) come in through the same review with --via tape:
read and scored the same way, but tagged 'tape' instead of 'manual', so the cleanup treats them like any discovered
wallet and drops the ones that don't hold up on our own scoring. A wallet already tagged 'manual' keeps that tag.

Tape candidates that are quiet lately (Hasan, Dec 20: no bets in the last 30 days) come in with --via hold: tagged
'hold', they stay tracked while they don't bet, like a wallet on a profit leaderboard, so the nightly reads them again
as soon as they do. Review keeps one even with no game bets, and the cleanup's low-activity and no-bets rules pass it;
a bot, hedger or settled neutral wallet still goes. Their role comes from the scoring like any wallet's.
"""
from __future__ import annotations

import json
import logging
import re
import time
from datetime import date
from urllib.parse import quote, unquote

from . import config, picks, scoring, sync
from .client import PolymarketClient

log = logging.getLogger(__name__)

WALLET = re.compile(r"0x[0-9a-fA-F]{40}")
PROFILE = re.compile(r"polymarket\.com/(?:[a-z]{2}/)?(?:profile/@?|@)([A-Za-z0-9_.-]+)", re.I)
PROFILE_WALLET = re.compile(r'"proxyWallet"\s*:\s*"(0x[0-9a-fA-F]{40})"')

VERDICTS = {"tail": "tail", "light_tail": "hold", "fade": "fade", "neutral": "neutral",
            "thin": "too few bets", "excluded": "bot or hedger"}

ADD = """
INSERT INTO sources (wallet, name, x_handle, discovered_via, lb_pnl, lb_vol)
VALUES (%(wallet)s, %(name)s, %(x)s, ARRAY[%(via)s::text], %(pnl)s, %(vol)s)
ON CONFLICT (wallet) DO UPDATE SET
    name = COALESCE(EXCLUDED.name, sources.name),
    x_handle = COALESCE(NULLIF(EXCLUDED.x_handle, ''), sources.x_handle),
    discovered_via = CASE WHEN %(via)s::text = ANY(sources.discovered_via) THEN sources.discovered_via
                          ELSE sources.discovered_via || %(via)s::text END,
    lb_pnl = COALESCE(EXCLUDED.lb_pnl, sources.lb_pnl),
    lb_vol = COALESCE(EXCLUDED.lb_vol, sources.lb_vol),
    active = true
"""

LIFETIME = """
UPDATE sources SET name = COALESCE(%s, name), lb_pnl = COALESCE(%s, lb_pnl), lb_vol = COALESCE(%s, lb_vol)
WHERE wallet = %s
"""


def parse_inputs(texts: list[str]) -> list[tuple[str, str, str]]:
    """Addresses (0x and 40 hex digits), profile links (polymarket.com/profile/0x..., polymarket.com/@name) and
    names, separated by spaces, commas or new lines: [(kind, value, as given)], kind 'wallet', 'name' or 'bad'
    (a link that isn't to a profile)."""
    out, seen = [], set()
    for text in texts:
        for item in re.split(r"[\s,;]+", text or ""):
            item = item.strip().strip("<>()[]\"'")
            if not item:
                continue
            plain = unquote(item)
            m = WALLET.search(plain)
            p = PROFILE.search(plain)
            if m:
                key = ("wallet", m.group(0).lower())
            elif p:
                key = ("name", p.group(1))
            elif "/" in plain or plain.lower().startswith("http"):
                key = ("bad", item)
            else:
                key = ("name", plain.lstrip("@"))
            if key[1] and key not in seen:
                seen.add(key)
                out.append((key[0], key[1], item))
    return out


def resolve_name(client: PolymarketClient, name: str) -> str | None:
    """A profile name to its wallet: Gamma's profile search, then the profile page itself."""
    want = name.lower()
    try:
        body = client.gamma("/public-search", {"q": name, "search_profiles": "true", "limit_per_type": 20})
        for p in (body or {}).get("profiles") or []:
            names = {str(p.get(k) or "").lower() for k in ("name", "pseudonym", "username")}
            w = str(p.get("proxyWallet") or p.get("proxy_wallet") or "")
            if want in names and WALLET.fullmatch(w):
                return w.lower()
    except Exception as e:  # noqa: BLE001 - the page below is the fallback
        log.info("profile search for %s failed: %s", name, e)
    try:
        r = client.http.get(f"https://polymarket.com/@{quote(name)}", follow_redirects=True)
        m = PROFILE_WALLET.search(r.text) if r.status_code == 200 else None
        if m:
            return m.group(1).lower()
    except Exception as e:  # noqa: BLE001
        log.info("profile page for %s failed: %s", name, e)
    return None


URL = re.compile(r"https?://[^\s\"'<>]+")


def resolve_link(client: PolymarketClient, url: str) -> tuple[str, str] | None:
    """A link that isn't a Polymarket profile itself, such as a t.co short link from X: follow it and read the
    profile it lands on (its address or name). None if it doesn't lead to one."""
    try:
        r = client.http.get(url if url.lower().startswith("http") else "https://" + url, follow_redirects=True)
    except Exception as e:  # noqa: BLE001
        log.info("link %s failed: %s", url, e)
        return None
    # Where it landed, then any link on the page (t.co answers some clients with a page that refreshes to it)
    for found in [str(r.url)] + URL.findall(r.text or "")[:50]:
        got = parse_inputs([found])
        if got and got[0][0] != "bad" and "polymarket.com" in found.lower():
            return got[0][0], got[0][1]
    m = PROFILE_WALLET.search(r.text or "") if "polymarket.com" in str(r.url).lower() else None
    return ("wallet", m.group(1).lower()) if m else None


def lifetime(client: PolymarketClient, wallet: str) -> dict | None:
    """The wallet's all-time standing on the sports profit board, at any rank: pnl, volume, rank_pnl, user_name,
    x_username (None if the lookup fails)."""
    try:
        body = client.data("/v2/leaderboard", category="sports", time_period="all", sort_by="PNL", user=wallet)
    except Exception as e:  # noqa: BLE001
        log.info("lifetime lookup for %s failed: %s", wallet, e)
        return None
    if isinstance(body, dict) and isinstance(body.get("data"), (dict, list)):
        body = body["data"]
    if isinstance(body, list):
        body = next((b for b in body if str(b.get("user_id") or wallet).lower() == wallet), None)
    return body if isinstance(body, dict) else None


def _num(v):
    try:
        return None if v in (None, "") else float(v)
    except (TypeError, ValueError):
        return None


def _life_row(life: dict | None) -> tuple:
    life = life or {}
    return (life.get("user_name") or None, _num(life.get("pnl")), _num(life.get("vol", life.get("volume"))))


# Sent by hand (kept for good), a research tape candidate (the cleanup may drop it), or a quiet tape candidate on
# hold (kept while it doesn't bet; see the module doc).
VIA = ("manual", "tape", "hold")


def add_wallets(conn, found: list[tuple[str, dict | None]], via: str = "manual") -> None:
    """Track each wallet, tagged via (see VIA), with its lifetime record and profile name where the lookup gave
    them. A wallet removed by an earlier cleanup is back: its removed_wallets row goes, so discovery treats it as
    tracked."""
    if via not in VIA:
        raise ValueError(f"via must be one of {VIA}, not {via!r}")
    with conn.cursor() as cur:
        cur.executemany(ADD, [{"wallet": w, "name": name, "x": (life or {}).get("x_username") or None, "via": via,
                               "pnl": pnl, "vol": vol}
                              for w, life in found for name, pnl, vol in [_life_row(life)]])
        cur.execute("DELETE FROM removed_wallets WHERE wallet = ANY(%s)", ([w for w, _ in found],))
    conn.commit()


def refresh_lifetime(conn, client: PolymarketClient) -> int:
    """The nightly keeps the reviewed wallets' lifetime records current (hand-picked and tape candidates): its board
    read covers the top 1,000 only. A bot it stopped reading stays stopped."""
    wallets = [r["wallet"] for r in conn.execute(
        "SELECT wallet FROM sources WHERE discovered_via && %s::text[] ORDER BY wallet", (list(VIA),))]
    conn.commit()
    rows = [(*_life_row(life), w) for w in wallets if (life := lifetime(client, w))]
    with conn.cursor() as cur:
        cur.executemany(LIFETIME, rows)
    conn.commit()
    return len(rows)


def _why(r: dict) -> str:
    """The verdict's reason in a few words, from the scores row."""
    why = _reason(r)
    if "refunds" in (r["flags"] or []):
        why += "; many of its bets were on markets refunded at 50/50, which don't count"
    return why


def _reason(r: dict) -> str:
    n, lag, se, pnl = r["n_clv"], r["lag_clv"], r["lag_clv_se"], r["pnl"]
    role = r["role"]
    if role is None:
        return f"no game bets of ${config.MIN_PICK_USDC:.0f} or more in the last {config.LOOKBACK_DAYS} days"
    if role == "excluded":
        return "flags: " + ", ".join(f for f in r["flags"] if f in scoring.EXCLUDE_FLAGS)
    big = "big_bettor" in (r["flags"] or [])
    line = f"CLV {lag:+.2f} ± {scoring.LUCK_Z * se:.2f} points over {n} bets" if se else f"{n} bets"
    money = f"${pnl:,.0f} over 90 days".replace("$-", "-$") if pnl is not None else "no settled bets"
    if role == "thin" and big:  # a big bettor short of 50 bets that isn't a tail or hold
        if lag is not None and lag > 0:
            return f"big bettor above the close ({line}) but {money}, and not a proven lifetime winner"
        return f"big bettor, but not above the close ({line})"
    if role == "thin":
        return (f"{n} bets with a closing line, of the {config.MIN_SETTLED} needed "
                f"({config.BIG_MIN_BETS} if they average ${config.BIG_AVG_BET:,.0f}+)")
    if role == "light_tail" and "consistent_winner" in (r["flags"] or []):
        won, settled = r.get("wins") or 0, r.get("n_settled") or 0
        return (f"consistent winner: won {won} of {settled} settled bets ({won / max(settled, 1):.0%}) and up "
                f"{money}; {line}")
    if role == "tail" and big:
        return f"big bettor (${config.BIG_AVG_BET:,.0f}+ a bet) above the close ({line}) and up {money}"
    if role == "light_tail" and big:
        return f"big bettor (${config.BIG_AVG_BET:,.0f}+ a bet) above the close ({line}) but {money}; a lifetime winner"
    if role == "tail":
        return f"beats the line ({line}) and up {money}"
    if role == "light_tail":
        return f"beats the line ({line}) but {money}; a lifetime winner"
    if role == "fade":
        return f"loses to the line ({line}) and {money}"
    if se and abs(lag) <= scoring.LUCK_Z * se:
        return f"no clear edge: {line}, {money}"
    if lag > 0:
        return f"beats the line ({line}) but {money}, and not a proven lifetime winner"
    return f"loses to the line ({line}) but {money}"


def verdicts(conn, wallets: list[str], day: date, given: dict[str, str], extra: dict[str, dict],
             held_back: bool = False) -> list[dict]:
    rows = conn.execute(
        """SELECT src.wallet, src.name, src.lb_pnl, src.active, src.last_sync_at, s.role, s.n_clv, s.n_settled,
                  s.wins, s.losses, s.staked, s.pnl, s.roi, s.units, s.raw_clv, s.lag_clv, s.lag_clv_se, s.rating,
                  s.median_stake, s.flags, s.by_sport
           FROM sources src LEFT JOIN scores s ON s.wallet = src.wallet AND s.day = %s
           WHERE src.wallet = ANY(%s)""", (day, wallets)).fetchall()
    conn.commit()
    out = []
    for r in sorted(rows, key=lambda r: wallets.index(r["wallet"])):
        num = {k: (float(r[k]) if r[k] is not None else None)
               for k in ("lb_pnl", "staked", "pnl", "roi", "units", "raw_clv", "lag_clv", "lag_clv_se", "rating",
                         "median_stake")}
        rec = {**dict(r), **num}
        sports = sorted((r["by_sport"] or {}).items(), key=lambda kv: -kv[1].get("n", 0))[:3]
        if not r["active"]:
            verdict, why = "bot", "too many trades even on games alone to read; not tracked"
        elif r["last_sync_at"] is None:
            verdict = "not read yet"
            why = ("the database is near the free plan's 500 MB limit, so it couldn't be read in full" if held_back
                   else "its trades couldn't be read this run; the next scan reads it")
        else:
            verdict, why = VERDICTS.get(r["role"], "no bets"), _why(rec)
        out.append({
            "input": given.get(r["wallet"], r["wallet"]), "wallet": r["wallet"], "name": r["name"],
            "verdict": verdict, "why": why,
            "n_clv": r["n_clv"], "settled": r["n_settled"], "wins": r["wins"], "losses": r["losses"],
            "lag_clv": num["lag_clv"], "lag_clv_se": num["lag_clv_se"], "raw_clv": num["raw_clv"],
            "pnl_90d": num["pnl"], "roi": num["roi"], "units": num["units"], "rating": num["rating"],
            "life_pnl": num["lb_pnl"], "life_rank": (extra.get(r["wallet"]) or {}).get("rank"),
            "was_tracked": (extra.get(r["wallet"]) or {}).get("was_tracked"),
            "median_stake": num["median_stake"], "flags": r["flags"],
            "sports": ", ".join(f"{s} {v.get('n')}" for s, v in sports),
            "profile": f"https://polymarket.com/profile/{r['wallet']}",
        })
    return out


def review(conn, client: PolymarketClient, texts: list[str], deadline: float | None = None,
           via: str = "manual") -> list[dict]:
    """Add, read and score the wallets named in texts, tagged via (see VIA); one verdict per input (see the module
    doc)."""
    deadline = deadline or time.time() + 45 * 60
    results, found, given = [], [], {}
    for kind, value, as_given in parse_inputs(texts):
        if kind == "bad":
            landed = resolve_link(client, value)
            if not landed:
                results.append({"input": as_given, "verdict": "not found",
                                "why": "the link doesn't lead to a Polymarket profile; send the profile link or "
                                       "the 0x address"})
                continue
            kind, value = landed
        w = value if kind == "wallet" else resolve_name(client, value)
        if not w:
            results.append({"input": as_given, "verdict": "not found",
                            "why": "no Polymarket profile found by that name; send the 0x address instead"})
            continue
        if w in given:
            continue
        life = lifetime(client, w)
        if kind == "name" and life and life.get("user_name") and str(life["user_name"]).lower() != value.lower():
            log.warning("%s resolved to %s, whose profile name is %s", value, w, life["user_name"])
        given[w] = as_given
        found.append((w, life))
    if not found:
        return results
    wallets = [w for w, _ in found]
    tracked = {r["wallet"] for r in conn.execute("SELECT wallet FROM sources WHERE wallet = ANY(%s)", (wallets,))}
    conn.commit()
    extra = {w: {"rank": (life or {}).get("rank_pnl"), "was_tracked": w in tracked} for w, life in found}
    add_wallets(conn, found, via)
    stats = sync.sync_all(conn, client, deadline=deadline, only=wallets)
    log.info("review: read %d wallets: %s", len(wallets), stats)
    log.info("review: picks settled: %d", picks.settle_picks(conn))
    ids = [r["id"] for r in conn.execute("SELECT id FROM sources WHERE wallet = ANY(%s)", (wallets,))]
    conn.commit()
    log.info("review: price histories: %d", picks.fetch_prices(conn, client, deadline=deadline, wallet_ids=ids))
    # Into the latest scores day, so views of "today's" scores (the card, the leaderboard) include these wallets
    day = conn.execute("SELECT max(day) AS d FROM scores").fetchone()["d"] or date.today()
    conn.commit()
    log.info("review: roles on %s: %s", day, scoring.score_all(conn, day=day, wallets=wallets))
    out = verdicts(conn, wallets, day, given, extra, held_back=stats.get("held_back", 0) > 0)
    if via != "hold":  # a wallet on hold stays even with no game bets: it's kept for when it bets again
        log.info("review: not kept, no game bets: %s", sorted(drop_idle(conn, out)))
    return out + results


DROP_IDLE = """
DELETE FROM sources s WHERE s.wallet = ANY(%s) AND s.last_sync_at IS NOT NULL
   AND NOT EXISTS (SELECT 1 FROM picks p WHERE p.wallet_id = s.id)
RETURNING s.wallet
"""


def drop_idle(conn, out: list[dict]) -> set[str]:
    """A wallet this review added that turned out to have no game bets at all (not a sports bettor, or not one
    lately) isn't kept: the manual tag would otherwise keep it tracked for good."""
    idle = [v["wallet"] for v in out if v["verdict"] == "no bets" and not v.get("was_tracked")]
    dropped = {r["wallet"] for r in conn.execute(DROP_IDLE, (idle,))} if idle else set()
    conn.commit()
    for v in out:
        if v["wallet"] in dropped:
            v["why"] += "; not tracked"
    return dropped


def print_verdicts(rows: list[dict]) -> None:
    for r in rows:
        print("REVIEW " + json.dumps(r, default=str))
