/** Cloudflare Worker hourly dispatcher for M1 (M1-btc-master-data-packet-hub).

Explicitly prevents sequential duplicate hourly runs across `schedule`,
`workflow_dispatch`, and external triggers by checking GitHub Actions run
history for the current UTC hour slot before dispatching.

Secrets required (never commit values):
  - GH_DISPATCH_PAT: fine-grained GitHub PAT scoped strictly to
    `Actions: Read and write` on `aikeluargalee-tech/M1-btc-master-data-packet-hub`.
  - MANUAL_RECOVERY_TOKEN (optional): bearer token for authenticated manual
    recovery calls (`POST /dispatch?force=1`).
*/

const OWNER = "aikeluargalee-tech";
const REPO = "M1-btc-master-data-packet-hub";
const WORKFLOW = "build.yml";
const REF = "main";
const GH_API = `https://api.github.com/repos/${OWNER}/${REPO}/actions/workflows/${WORKFLOW}`;

function ghHeaders(pat) {
  return {
    Authorization: `Bearer ${pat}`,
    Accept: "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28",
    "User-Agent": "m1-cloudflare-cron-dispatcher/1.0",
  };
}

function utcHourBucket(isoOrDate) {
  const d = typeof isoOrDate === "string" ? new Date(isoOrDate) : isoOrDate;
  return d.toISOString().slice(0, 13); // "YYYY-MM-DDTHH"
}

async function hasExistingRunForHour(pat, targetHour) {
  const url = `${GH_API}/runs?per_page=15`;
  const resp = await fetch(url, { headers: ghHeaders(pat) });
  if (!resp.ok) {
    throw new Error(`runs lookup failed: HTTP ${resp.status}`);
  }
  const data = await resp.json();
  const runs = Array.isArray(data.workflow_runs) ? data.workflow_runs : [];
  for (const run of runs) {
    // Active run anywhere blocks duplicate dispatch immediately.
    if (run.status === "queued" || run.status === "in_progress" || run.status === "waiting") {
      return { skip: true, reason: `active_run:${run.id}:${run.status}` };
    }
    // Completed successful run in the same UTC hour (from schedule, manual, or external).
    if (utcHourBucket(run.created_at) === targetHour && run.conclusion === "success") {
      return { skip: true, reason: `already_succeeded_hour:${targetHour}:${run.id}:${run.event}` };
    }
  }
  return { skip: false, reason: "no_run_for_hour" };
}

async function dispatchWorkflow(pat, { force = false } = {}) {
  const now = new Date();
  const hourBucket = utcHourBucket(now);
  if (!force) {
    const check = await hasExistingRunForHour(pat, hourBucket);
    if (check.skip) {
      return { dispatched: false, hour_utc: hourBucket, reason: check.reason };
    }
  }
  const resp = await fetch(`${GH_API}/dispatches`, {
    method: "POST",
    headers: { ...ghHeaders(pat), "Content-Type": "application/json" },
    body: JSON.stringify({ ref: REF }),
  });
  if (resp.status !== 204) {
    throw new Error(`dispatch failed: HTTP ${resp.status}`);
  }
  return { dispatched: true, hour_utc: hourBucket, forced: force };
}

export default {
  async scheduled(event, env, ctx) {
    if (!env.GH_DISPATCH_PAT) {
      console.error("Missing GH_DISPATCH_PAT secret");
      return;
    }
    ctx.waitUntil(
      dispatchWorkflow(env.GH_DISPATCH_PAT, { force: false })
        .then((res) => console.log("scheduled_result", JSON.stringify(res)))
        .catch((err) => console.error("scheduled_error", err.message)),
    );
  },

  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname === "/health") {
      return new Response(JSON.stringify({ ok: true, workflow: WORKFLOW, ref: REF }), {
        headers: { "Content-Type": "application/json" },
      });
    }
    if (request.method === "POST" && url.pathname === "/dispatch") {
      if (!env.MANUAL_RECOVERY_TOKEN) {
        return new Response("manual endpoint disabled", { status: 403 });
      }
      const auth = request.headers.get("Authorization") || "";
      if (auth !== `Bearer ${env.MANUAL_RECOVERY_TOKEN}`) {
        return new Response("unauthorized", { status: 401 });
      }
      const force = url.searchParams.get("force") === "1";
      try {
        const res = await dispatchWorkflow(env.GH_DISPATCH_PAT, { force });
        return new Response(JSON.stringify(res), {
          headers: { "Content-Type": "application/json" },
        });
      } catch (err) {
        return new Response(JSON.stringify({ error: err.message }), {
          status: 502,
          headers: { "Content-Type": "application/json" },
        });
      }
    }
    return new Response("not found", { status: 404 });
  },
};
