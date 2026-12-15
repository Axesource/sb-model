// tail-watch: the fast trigger, paper only. pg_cron calls it every minute (sbmodel/fastwatch.sql has the tables).
// It reads the newest trades of every tail from Polymarket's Data API and paper-bets a market the
// first time one of them buys a side of it before the game, reading the exchange's book at that moment.
// Since Dec 14 (ask 6) that bet is a resting buy at the best bid, cancelled at the start (entry 'bid'): taking the
// ask lost about a point a bet after the fee over its first 1,558 signals. What taking the ask would have got is
// still recorded (clv, clv_net) for comparison, but a 'bid' signal books no taker P&L; signals before then
// (entry 'ask') took the ask and graded both ways.
// It then grades each paper bet: the closing price (last before the start) and CLV once the game starts, the result
// once it settles. It never places an order and holds no trading keys.
import postgres from "npm:postgres@3.4.5";

const DATA = "https://data-api.polymarket.com";
const GAMMA = "https://gamma-api.polymarket.com";
const CLOB = "https://clob.polymarket.com";
// Sides and totals only, as in sbmodel/config.py MAIN_LINES: the only markets the tracker scores.
const MAIN_LINES = new Set(["moneyline", "spreads", "totals", "child_moneyline", "map_handicap", "both_teams_to_score"]);
const OVERLAP = 600; // re-read the last 10 minutes each run: a trade can reach the feed after newer ones
const FIRST_LOOK = 900; // a wallet that just became a tail: start 15 minutes back, no older history
const MIN_USDC = Number(Deno.env.get("FAST_MIN_USDC") ?? "20"); // a tail's buys on the side before we follow
const STAKE = Number(Deno.env.get("FAST_STAKE") ?? "100"); // paper dollars a bet
const MAX_SPREAD = 0.05; // a real market: bid and ask at most 5 cents apart, as on the card
const MIN_PRICE = 0.03;
const MAX_PRICE = 0.97; // the tracker leaves out bets at 97c and up
const UA = { "User-Agent": "sb-model-tail-watch/0.1" };

const sql = postgres(Deno.env.get("SUPABASE_DB_URL")!, {
  prepare: false,
  max: 2,
  idle_timeout: 20,
  connect_timeout: 15,
});

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

async function getJSON(url: string, tries = 3): Promise<any> {
  let last: unknown = null;
  for (let i = 0; i < tries; i++) {
    try {
      const r = await fetch(url, { headers: UA, signal: AbortSignal.timeout(15000) });
      if (r.status === 429 || r.status >= 500) {
        last = new Error(`${r.status} ${url.split("?")[0]}`);
        await sleep(400 * 2 ** i);
        continue;
      }
      if (!r.ok) throw new Error(`${r.status} ${url.split("?")[0]}: ${(await r.text()).slice(0, 200)}`);
      return await r.json();
    } catch (e) {
      last = e;
      await sleep(400 * 2 ** i);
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

function parseTs(v: unknown): number | null {
  if (!v) return null;
  let s = String(v).trim().replace(" ", "T");
  if (/[+-]\d\d$/.test(s)) s += ":00";
  else if (!/(Z|[+-]\d\d:\d\d)$/.test(s)) s += "Z";
  const t = Date.parse(s);
  return Number.isFinite(t) ? Math.floor(t / 1000) : null;
}

function jsonList(v: unknown): any[] {
  if (Array.isArray(v)) return v;
  try {
    const x = JSON.parse(String(v ?? "[]"));
    return Array.isArray(x) ? x : [];
  } catch {
    return [];
  }
}

const num = (v: unknown) => (v === null || v === undefined || v === "" ? null : Number(v));

type Market = {
  condition_id: string;
  tokens: string[];
  outcomes: string[];
  question: string | null;
  event_title: string | null;
  sport: string | null;
  market_type: string | null;
  gs: number | null;
  bid: number | null; // first outcome's
  ask: number | null;
  fee_rate: number;
  accepting: boolean;
  closed: boolean;
  prices: number[];
};

function parseMarket(m: any): Market {
  const ev = (m.events ?? [])[0] ?? {};
  const slug: string = ev.slug ?? m.slug ?? "";
  const smt = m.sportsMarketType ?? null;
  const fees = m.feeSchedule ?? {};
  return {
    condition_id: m.conditionId,
    tokens: jsonList(m.clobTokenIds).map(String),
    outcomes: jsonList(m.outcomes).map(String),
    question: m.question ?? null,
    event_title: ev.title ?? null,
    sport: slug ? slug.split("-")[0].toLowerCase() : null,
    market_type: smt,
    gs: parseTs(m.gameStartTime) ?? (smt ? parseTs(ev.startTime) : null),
    bid: num(m.bestBid),
    ask: num(m.bestAsk),
    fee_rate: m.feesEnabled ? Number(fees.rate ?? 0) : 0,
    accepting: m.acceptingOrders !== false,
    closed: !!m.closed,
    prices: jsonList(m.outcomePrices).map(Number),
  };
}

async function gammaMarkets(ids: string[], closed: boolean): Promise<Map<string, Market>> {
  const out = new Map<string, Market>();
  for (let i = 0; i < ids.length; i += 40) {
    const chunk = ids.slice(i, i + 40);
    const q = chunk.map((c) => `condition_ids=${c}`).join("&");
    const rows = await getJSON(`${GAMMA}/markets?${q}&closed=${closed}&limit=${chunk.length + 10}`);
    for (const m of rows ?? []) {
      const p = parseMarket(m);
      if (p.condition_id) out.set(p.condition_id, p);
    }
  }
  return out;
}

type Book = { bid: number | null; ask: number | null; src: string };

// Gamma's copy of the book: its best bid and ask are the first outcome's; the second outcome's are their mirror.
function gammaBook(m: Market, idx: number): Book {
  if (m.bid === null || m.ask === null) return { bid: null, ask: null, src: "gamma" };
  return idx === 0 ? { bid: m.bid, ask: m.ask, src: "gamma" } : { bid: 1 - m.ask, ask: 1 - m.bid, src: "gamma" };
}

// The side's own book, straight from the exchange at this moment (Gamma's copy can lag); Gamma's if that fails.
async function sideBook(m: Market, idx: number): Promise<Book> {
  try {
    const b = await getJSON(`${CLOB}/book?token_id=${m.tokens[idx]}`, 2);
    const px = (xs: any[]) => (xs ?? []).map((x: any) => Number(x.price)).filter((p: number) => p > 0 && p < 1);
    const bids = px(b?.bids), asks = px(b?.asks);
    if (bids.length && asks.length) return { bid: Math.max(...bids), ask: Math.min(...asks), src: "clob" };
  } catch {
    // fall through
  }
  return gammaBook(m, idx);
}

async function newTrades(now: number) {
  // Holds (role light_tail) don't trigger bets since Dec 15: tails only. A wallet not read in the last 6 hours was
  // not a tail then (a hold promoted at the nightly, say), so it starts like a new tail, not from its old marker:
  // its buys while it wasn't followed are not fresh signals.
  const tails = await sql`
    SELECT s.wallet, coalesce(nullif(src.name, ''), left(s.wallet, 10)) AS name, s.role,
           s.rating::float8 AS rating,
           CASE WHEN w.checked_at > now() - interval '6 hours' THEN w.last_ts END AS last_ts
    FROM scores s JOIN sources src USING (wallet) LEFT JOIN fast_watch w USING (wallet)
    WHERE s.day = (SELECT max(day) FROM scores) AND s.role = 'tail'`;
  const buys: any[] = [];
  const newest: [string, number][] = [];
  const errors: string[] = [];
  await pool(tails as any[], 6, async (t) => {
    const last = t.last_ts === null ? null : Number(t.last_ts);
    const start = last === null ? now - FIRST_LOOK : last - OVERLAP;
    let top = last ?? now - FIRST_LOOK;
    let cursor: string | null = null;
    try {
      for (let page = 0; page < 10; page++) {
        const base = `${DATA}/v2/activity?user=${t.wallet}&type=TRADE&start=${start}&sort_by=TIMESTAMP&sort_direction=ASC`;
        const body = await getJSON(cursor ? `${base}&cursor=${encodeURIComponent(cursor)}` : `${base}&limit=500`);
        const rows = body?.data ?? [];
        for (const r of rows) {
          const ts = Number(r.timestamp);
          if (ts > top) top = ts;
          if (String(r.side).toUpperCase() !== "BUY" || !r.token_id || !r.condition_id) continue;
          const size = Number(r.size ?? 0);
          buys.push({
            wallet: t.wallet, name: t.name, role: t.role, rating: t.rating, condition_id: r.condition_id,
            token_id: String(r.token_id), ts, price: Number(r.price), shares: size,
            usdc: Number(r.usdc_size ?? Number(r.price) * size),
          });
        }
        const pg = body?.pagination ?? {};
        cursor = pg.next_cursor ?? null;
        if (!pg.has_more || !cursor || !rows.length) break;
      }
      newest.push([t.wallet, top]);
    } catch (e) {
      errors.push(`${t.name}: ${e}`);
    }
  });
  return { tails: tails.length, buys, newest, errors };
}

async function placeBets(now: number, buys: any[]) {
  if (!buys.length) return { trades: 0, signals: 0 };
  const markets = await gammaMarkets([...new Set(buys.map((b) => b.condition_id))], false);
  // Only pre-game buys on a side or total of a game that hasn't started.
  const keep = buys.filter((b) => {
    const m = markets.get(b.condition_id);
    return m && m.market_type && MAIN_LINES.has(m.market_type) && m.gs && b.ts < m.gs && m.gs > now
      && m.tokens.includes(b.token_id);
  });
  if (!keep.length) return { trades: 0, signals: 0 };
  // One trade per order: fills of the same wallet, side and second are added up.
  const orders = new Map<string, any>();
  for (const b of keep) {
    const k = `${b.wallet}|${b.token_id}|${b.ts}`;
    const o = orders.get(k);
    if (!o) orders.set(k, { ...b });
    else {
      o.shares += b.shares;
      o.usdc += b.usdc;
      if (o.shares > 0) o.price = o.usdc / o.shares;
    }
  }
  // New or grown trades only: each run re-reads the last few minutes, and a fill can reach the feed late.
  const fresh: any[] = [];
  for (const b of orders.values()) {
    const r = await sql`
      WITH old AS (SELECT usdc FROM fast_trades WHERE wallet = ${b.wallet} AND token_id = ${b.token_id} AND ts = ${b.ts})
      INSERT INTO fast_trades (wallet, token_id, ts, condition_id, price, shares, usdc)
      VALUES (${b.wallet}, ${b.token_id}, ${b.ts}, ${b.condition_id}, ${b.price}, ${b.shares}, ${b.usdc})
      ON CONFLICT (wallet, token_id, ts) DO UPDATE
        SET price = CASE WHEN EXCLUDED.usdc > fast_trades.usdc THEN EXCLUDED.price ELSE fast_trades.price END,
            shares = GREATEST(fast_trades.shares, EXCLUDED.shares),
            usdc = GREATEST(fast_trades.usdc, EXCLUDED.usdc)
      RETURNING (SELECT usdc FROM old)::float8 AS before`;
    const before = r[0]?.before;
    if (before === null || before === undefined || b.usdc > Number(before) + 0.01) fresh.push(b);
  }
  fresh.sort((a, b) => a.ts - b.ts);
  let signals = 0;
  for (const b of fresh) {
    const m = markets.get(b.condition_id)!;
    const idx = m.tokens.indexOf(b.token_id);
    const existing = await sql`SELECT token_id, wallet FROM fast_signals WHERE condition_id = ${b.condition_id}`;
    if (existing.length) {
      const s = existing[0];
      if (s.wallet === b.wallet) continue;
      if (s.token_id === b.token_id) {
        await sql`UPDATE fast_signals SET backers = backers || ${b.name}::text
                  WHERE condition_id = ${b.condition_id} AND NOT (${b.name}::text = ANY(backers))`;
      } else {
        await sql`UPDATE fast_signals SET against = against || ${b.name}::text
                  WHERE condition_id = ${b.condition_id} AND NOT (${b.name}::text = ANY(against))`;
      }
      continue;
    }
    // Follow once the tail has put MIN_USDC on this side, at a price with room to move, in a real market.
    const tot = await sql`SELECT coalesce(sum(usdc), 0)::float8 AS usdc, min(ts)::bigint AS first,
                                 (sum(usdc) / nullif(sum(shares), 0))::float8 AS avg
                          FROM fast_trades WHERE wallet = ${b.wallet} AND token_id = ${b.token_id}`;
    const usdc = Number(tot[0].usdc);
    if (usdc < MIN_USDC || b.price < MIN_PRICE || b.price > MAX_PRICE) continue;
    if (!m.accepting) continue;
    const { bid, ask, src } = await sideBook(m, idx);
    if (bid === null || ask === null || bid <= 0 || ask >= 1 || ask - bid > MAX_SPREAD) continue;
    if (ask < MIN_PRICE || ask > MAX_PRICE) continue;
    const stake = STAKE;
    const r = await sql`
      INSERT INTO fast_signals (condition_id, token_id, other_token, outcome, sport, market_type, question,
                                event_title, game_start, wallet, name, role, rating, trade_ts, trade_price,
                                trade_usdc, bid, ask, fee_rate, stake, trigger_ts, book_src, entry)
      VALUES (${b.condition_id}, ${b.token_id}, ${m.tokens[1 - idx] ?? null}, ${m.outcomes[idx] ?? null}, ${m.sport},
              ${m.market_type}, ${m.question}, ${m.event_title}, to_timestamp(${m.gs}), ${b.wallet}, ${b.name},
              ${b.role}, ${b.rating}, ${Number(tot[0].first)}, ${Number(tot[0].avg)}, ${usdc}, ${bid}, ${ask},
              ${m.fee_rate}, ${stake}, ${b.ts}, ${src}, 'bid')
      ON CONFLICT DO NOTHING RETURNING id`;
    signals += r.length;
  }
  return { trades: fresh.length, signals };
}

// Closing price (last before the start) and CLV for bets whose game has started; then results once settled.
// Two ways in are graded: taking the ask (pays the taker fee), and resting a buy at the bid (makers pay no fee),
// which counts as filled if the price later traded at or below that bid before the start. A 'bid' signal's bet is
// the resting buy alone, so it books no taker P&L (pnl stays empty); its taker CLV is kept for comparison.
async function grade(now: number) {
  let graded = 0;
  const open = await sql`
    SELECT id, token_id, extract(epoch FROM game_start)::bigint AS gs, extract(epoch FROM detected_at)::bigint AS seen,
           bid, ask, fee_rate FROM fast_signals
    WHERE close_price IS NULL AND game_start < now() - interval '2 minutes' AND game_start > now() - interval '6 days'
    ORDER BY game_start LIMIT 25`;
  for (const s of open as any[]) {
    const gs = Number(s.gs), seen = Number(s.seen);
    const start = Math.max(Math.min(seen, gs - 3600), gs - 14 * 86400);
    let pts: any[] = [];
    // 1-minute prices are kept about a week; 5-minute ones about two months.
    for (const bucket of gs - start <= 6 * 86400 ? [60, 300] : [300]) {
      const body = await getJSON(
        `${DATA}/v2/prices-history?token_id=${s.token_id}&start=${start}&end=${gs + 1}&bucket_seconds=${bucket}`,
      );
      pts = (body?.data ?? []).filter((p: any) => Number(p.timestamp) < gs && Number(p.resolution_seconds) > 0);
      if (pts.length) break;
    }
    if (!pts.length) continue;
    pts.sort((a: any, b: any) => Number(a.timestamp) - Number(b.timestamp));
    const close = Number(pts[pts.length - 1].price);
    const bid = Number(s.bid), ask = Number(s.ask), fee = Number(s.fee_rate) * ask * (1 - ask);
    const filled = pts.some((p: any) => Number(p.timestamp) > seen && Number(p.price) <= bid);
    await sql`UPDATE fast_signals SET close_price = ${close}, clv = ${(close - ask) * 100},
                                      clv_mid = ${(close - (bid + ask) / 2) * 100}, clv_net = ${(close - ask - fee) * 100},
                                      maker_filled = ${filled}, clv_maker = ${filled ? (close - bid) * 100 : null},
                                      graded_at = now()
              WHERE id = ${s.id}`;
    graded++;
  }
  let settled = 0;
  const done = await sql`
    SELECT id, condition_id, token_id, bid, ask, fee_rate, stake, maker_filled, entry FROM fast_signals
    WHERE NOT settled AND game_start < now() - interval '3 hours' ORDER BY game_start LIMIT 40`;
  if (done.length) {
    const markets = await gammaMarkets([...new Set((done as any[]).map((s) => s.condition_id))], true);
    for (const s of done as any[]) {
      const m = markets.get(s.condition_id);
      if (!m || !m.closed) continue;
      const idx = m.tokens.indexOf(s.token_id);
      const p = m.prices[idx];
      const payout = p >= 0.99 ? 1 : p <= 0.01 ? 0 : Math.abs(p - 0.5) < 0.01 ? 0.5 : null;
      if (payout === null) continue;
      const ask = Number(s.ask), bid = Number(s.bid), stake = Number(s.stake), shares = stake / ask;
      const pnl = s.entry === "bid" ? null : shares * payout - stake - Number(s.fee_rate) * ask * (1 - ask) * shares;
      const pnlMaker = s.maker_filled ? (stake / bid) * payout - stake : null;
      await sql`UPDATE fast_signals SET payout = ${payout}, pnl = ${pnl}, pnl_maker = ${pnlMaker}, settled = true
                WHERE id = ${s.id}`;
      settled++;
    }
  }
  return { graded, settled };
}

async function tick() {
  const t0 = Date.now();
  const now = Math.floor(t0 / 1000);
  const res: any = { wallets: 0, trades: 0, signals: 0, graded: 0, settled: 0, errors: [] as string[] };
  try {
    const nt = await newTrades(now);
    res.wallets = nt.tails;
    res.errors.push(...nt.errors);
    const pb = await placeBets(now, nt.buys);
    Object.assign(res, pb);
    // Move each wallet's marker only after its trades are stored.
    for (const [w, ts] of nt.newest) {
      await sql`INSERT INTO fast_watch (wallet, last_ts, checked_at) VALUES (${w}, ${ts}, now())
                ON CONFLICT (wallet) DO UPDATE SET last_ts = GREATEST(fast_watch.last_ts, EXCLUDED.last_ts),
                                                   checked_at = now()`;
    }
    Object.assign(res, await grade(now));
  } catch (e) {
    res.errors.push(String(e));
  }
  res.ms = Date.now() - t0;
  try {
    await sql`INSERT INTO fast_runs (ms, wallets, trades, signals, graded, settled, error)
              VALUES (${res.ms}, ${res.wallets}, ${res.trades}, ${res.signals}, ${res.graded}, ${res.settled},
                      ${res.errors.length ? res.errors.join(" | ").slice(0, 2000) : null})`;
    if (new Date(t0).getUTCMinutes() === 0) {
      await sql`DELETE FROM fast_runs WHERE at < now() - interval '7 days'`;
      await sql`DELETE FROM fast_trades WHERE seen_at < now() - interval '30 days'`;
    }
  } catch (e) {
    res.errors.push(String(e));
  }
  return res;
}

Deno.serve(async (req) => {
  // pg_cron sends the key it keeps in Vault; nobody else can start a run.
  const key = req.headers.get("x-watch-key") ?? "";
  const ok = await sql`SELECT 1 FROM vault.decrypted_secrets WHERE name = 'tail_watch_key' AND decrypted_secret = ${key}`;
  if (!key || !ok.length) return new Response("unauthorized", { status: 401 });
  const res = await tick();
  return new Response(JSON.stringify(res), { headers: { "Content-Type": "application/json" } });
});
