# M1 External Hourly Scheduler — Cloudflare Workers (Zero Recurring Cost)

> **Status:** Ready to deploy (**not yet activated**). Do not deploy until owner approves.

Calls GitHub Actions `workflow_dispatch` on `aikeluargalee-tech/M1-btc-master-data-packet-hub` (`build.yml`, `main`) every hour at `:41 UTC` (`:41 SGT`). Explicitly prevents **sequential duplicate hourly runs** across `schedule`, `workflow_dispatch`, and external triggers by inspecting GitHub Actions run history for the current `YYYY-MM-DDTHH` UTC hour before dispatching.

## 1. Security Controls (Least Privilege)
1. Create a **fine-grained GitHub PAT**:
   - **Resource owner:** `aikeluargalee-tech`
   - **Repository access:** Only select `M1-btc-master-data-packet-hub`
   - **Permissions:** `Actions: Read and write` (no `Contents`, `Metadata` read-only, no admin)
   - **Expiration:** Set rotation reminder (e.g., 90 days)
2. Store credentials strictly as encrypted Cloudflare Worker secrets (never commit to Git).

## 2. Deployment Steps
```bash
cd scheduler/cloudflare-worker
npx wrangler login
npx wrangler secret put GH_DISPATCH_PAT
# Optional: enable authenticated manual recovery endpoint (/dispatch?force=1)
npx wrangler secret put MANUAL_RECOVERY_TOKEN
npx wrangler deploy
```

## 3. Duplicate-Run Prevention
- Before calling `POST .../dispatches`, `hasExistingRunForHour()` fetches the latest 15 runs of `build.yml`.
- Skips dispatch if:
  - Any run is `queued`, `in_progress`, or `waiting`; OR
  - Any run in the same `YYYY-MM-DDTHH` UTC hour already finished with `conclusion === "success"` (regardless of trigger event: `schedule` or `workflow_dispatch`).
- GitHub Actions `concurrency: { group: m1-master-packet-v1, cancel-in-progress: false }` remains as a second layer of protection.

## 4. Manual Recovery & Verification
- **GitHub UI:** Click **Run workflow** on `build.yml` at any time (always works independently of the Worker).
- **Authenticated Worker Recovery (if `MANUAL_RECOVERY_TOKEN` is set):**
  ```bash
  curl -X POST "https://<worker-subdomain>.workers.dev/dispatch?force=1" \
    -H "Authorization: Bearer <MANUAL_RECOVERY_TOKEN>"
  ```
- **24-Hour Verification:**
  1. Confirm Worker Cron logs (`npx wrangler tail`) show `scheduled_result` with `dispatched: true` or `already_succeeded_hour`.
  2. Confirm `build.yml` executes once per hour across 24 consecutive UTC hours (`24/24`).
  3. Confirm GitHub Pages JSON updates with fresh `generated_at_utc` / `generated_at_sgt` (`UTC+8`).
