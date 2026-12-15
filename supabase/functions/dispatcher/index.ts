// dispatcher: starts the pipeline's GitHub runs on time. pg_cron calls it at 23 minutes past every hour
// (sbmodel/dispatch.sql); at the hours below, Toronto time, it asks GitHub to start the "nightly" workflow with
// that slot's command. GitHub's own schedule fires its slots hours late or not at all (Dec 12-14: no scheduled
// run started between 11:20 AM and 8 PM Toronto), so the card went stale before the evening games.
// It needs a GitHub token that may start Actions runs on this repository (fine-grained, sb-model only,
// Actions: read and write), kept as the Edge Function secret GITHUB_DISPATCH_TOKEN. Until there is one it only
// notes that in dispatch_log. The run itself reads the database password from the repository's secrets.
import postgres from "npm:postgres@3.4.5";

const REPO = "Axesource/sb-model";
const WORKFLOW = "nightly.yml";
const TZ = "America/Toronto";
// Toronto hour -> command. "auto" is the nightly when it's due, else a pre-game run. The afternoon and evening
// slots are plain pre-game runs, so a late nightly never takes the place of the refresh before the games.
const DAILY: Record<number, string> = {
  5: "auto",
  8: "auto",
  11: "auto",
  15: "pregame", // before the 4 PM games; a first look at the evening for the resting bids
  18: "pregame", // before the 7 PM games
  19: "pregame", // before the 7:30 and 8:15 PM games
  21: "pregame", // before the 10 PM games
};
const WEEKEND: Record<number, string> = { 12: "pregame" }; // Saturday and Sunday: before the 1 PM games
const QUIET_MIN = 20; // skip a slot when a run started this recently (a run by hand, or GitHub's own schedule)
const MANUAL = new Set(["auto", "pregame", "nightly", "grade"]); // what a call with the key may ask for by name
const GH_HEADERS = {
  Accept: "application/vnd.github+json",
  "X-GitHub-Api-Version": "2022-11-28",
  "User-Agent": "sb-model/0.1",
};

const sql = postgres(Deno.env.get("SUPABASE_DB_URL")!, {
  prepare: false,
  max: 1,
  idle_timeout: 20,
  connect_timeout: 15,
});

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function torontoNow(d = new Date()) {
  const parts = Object.fromEntries(
    new Intl.DateTimeFormat("en-US", { timeZone: TZ, hour: "numeric", hourCycle: "h23", weekday: "short" })
      .formatToParts(d)
      .map((p) => [p.type, p.value]),
  );
  return { hour: Number(parts.hour), weekday: String(parts.weekday) };
}

function gh(path: string, token: string, init: RequestInit = {}) {
  return fetch(`https://api.github.com${path}`, {
    ...init,
    headers: { ...GH_HEADERS, Authorization: `Bearer ${token}` },
    signal: AbortSignal.timeout(15000),
  });
}

async function note(slot: string, command: string, ok: boolean | null, status: number | null, msg: string) {
  await sql`INSERT INTO dispatch_log (slot, command, ok, http_status, note)
            VALUES (${slot}, ${command}, ${ok}, ${status}, ${msg.slice(0, 500)})`;
  await sql`DELETE FROM dispatch_log WHERE at < now() - interval '60 days'`;
}

Deno.serve(async (req) => {
  // pg_cron sends the key it keeps in Vault; nobody else can start a run.
  const key = req.headers.get("x-dispatch-key") ?? "";
  const auth = await sql`SELECT 1 FROM vault.decrypted_secrets WHERE name = 'dispatch_key' AND decrypted_secret = ${key}`;
  if (!key || !auth.length) return new Response("unauthorized", { status: 401 });

  const body = await req.json().catch(() => ({}));
  const { hour, weekday } = torontoNow();
  const weekend = weekday === "Sat" || weekday === "Sun";
  let slot = `${weekday} ${hour}:23 Toronto`;
  let command: string | undefined = (weekend ? WEEKEND[hour] : undefined) ?? DAILY[hour];
  if (body.command) {
    if (!MANUAL.has(body.command)) return json({ ok: false, reason: "command not allowed" }, 400);
    command = body.command;
    slot = "by hand";
  }
  if (!command) return json({ ok: true, skipped: "not a slot", hour, weekday });

  const token = Deno.env.get("GITHUB_DISPATCH_TOKEN") ?? "";
  if (!token) {
    await note(slot, command, null, null, "no GITHUB_DISPATCH_TOKEN secret yet");
    return json({ ok: false, reason: "no token" });
  }
  try {
    const since = new Date(Date.now() - QUIET_MIN * 60_000).toISOString();
    const listed = await gh(
      `/repos/${REPO}/actions/workflows/${WORKFLOW}/runs?per_page=5&created=${encodeURIComponent(">=" + since)}`,
      token,
    );
    if (!listed.ok) {
      await note(slot, command, false, listed.status, `listing runs: ${(await listed.text()).slice(0, 300)}`);
      return json({ ok: false, status: listed.status }, 502);
    }
    const runs = (await listed.json()).workflow_runs ?? [];
    if (runs.length && !body.force) {
      await note(slot, command, true, listed.status, `skipped: a run started at ${runs[0].created_at}`);
      return json({ ok: true, skipped: "a run started recently" });
    }
    const r = await gh(`/repos/${REPO}/actions/workflows/${WORKFLOW}/dispatches`, token, {
      method: "POST",
      body: JSON.stringify({ ref: "main", inputs: { command } }),
    });
    const msg = r.ok ? "dispatched" : (await r.text()).slice(0, 300);
    await note(slot, command, r.ok, r.status, msg);
    return json({ ok: r.ok, status: r.status, command }, r.ok ? 200 : 502);
  } catch (e) {
    await note(slot, command, false, null, String(e));
    return json({ ok: false, error: String(e) }, 500);
  }
});
