# Codex Handover — M1: BTC Master Data Packet Hub & MCP

**Handover Date:** 2026-12-23 UTC / 2026-12-23 SGT (UTC+8)  
**Repository:** `https://github.com/aikeluargalee-tech/M1-btc-master-data-packet-hub` (`main`)  
**GitHub Pages Viewer:** `https://aikeluargalee-tech.github.io/M1-btc-master-data-packet-hub/`  
**Live JSON Feed:** `https://aikeluargalee-tech.github.io/M1-btc-master-data-packet-hub/data/master_packet_v1.json`  
**Live JSON Schema:** `https://aikeluargalee-tech.github.io/M1-btc-master-data-packet-hub/schema/master_packet_v1.schema.json`  

---

## 1. Mission & Identity

**M1: BTC Master Data Packet Hub & MCP** (`M1-btc-master-data-packet-hub`) is the standalone canonical BTC telemetry backbone (`master_packet_v1`, schema `1.0.0`). Its job is to fetch primary public data directly (with zero API keys and zero upstream project dependencies), normalize every metric into a strict fail-closed envelope, publish hourly snapshots via GitHub Actions to GitHub Pages with a one-click **Copy data packet** UI, and expose a thin read-only `stdio` MCP facade for AI clients.

Downstream workflows pair a master analytical prompt with M1's standardized data packet rather than embedding scraping logic or opinionated labels inside the data layer.

---

## 2. Repository Map

```text
M1-btc-master-data-packet-hub/
├── AGENTS.md                                  # Codex repo-level operating rules
├── README.md                                  # Quickstart, feeds, rules
├── pyproject.toml                             # Pure stdlib core; [mcp] & [dev] extras
├── index.html                                 # GitHub Pages UI (Copy Data Packet, Copy JSON, Pack #)
├── .nojekyll                                  # Disables Jekyll on GitHub Pages
├── .github/workflows/build.yml                # Hourly cron (:41 UTC / :41 SGT) + workflow_dispatch
├── config/contract_v1.json                    # Sources, RSS feeds, staleness & skew thresholds, cross-checks
├── schema/master_packet_v1.schema.json        # JSON Schema Draft 2020-12 contract
├── data/master_packet_v1.json                 # Latest committed packet snapshot
├── docs/
│   ├── PAPER.md                               # Technical architecture & specification paper
│   └── CODEX_HANDOVER.md                      # This handover document
├── src/btc_packet_hub/
│   ├── __init__.py                            # PACKET_NAME, SCHEMA_VERSION, __version__
│   ├── __main__.py                            # `python -m btc_packet_hub` entrypoint
│   ├── cli.py                                 # Commands: build, validate, health, get-metric
│   ├── timefmt.py                             # Pinned UTC & SGT formatters, epoch/ISO parsers
│   ├── fetcher.py                             # SSRF URL guard, retries, byte cap, sha256, atomic JSON write
│   ├── envelope.py                            # make_metric (CONFLICT->MISSING->STALE->OK), bounds, spoke health
│   ├── indicators.py                          # Closed-bar kline filter, CVD, VP, fractals, Wilder RSI/ATR/ADX, VWAP
│   ├── crosscheck.py                          # 5 non-blending cross-checks across venues/bars
│   ├── neutrality.py                          # Zero-judgement scanner + verbatim exemption
│   ├── normalize.py                           # Orchestration, domain bounds, content_hash, pack_no tracking
│   ├── mcp_server.py                          # PacketService + read-only stdio FastMCP server
│   └── collectors/
│       ├── spot.py                            # binance_spot (data-api.binance.vision), spot_venues (Coinbase/Kraken)
│       ├── derivs.py                          # okx_market (BTC-USDT-SWAP + Perp CVD), deribit_options (DVOL/IV/OI)
│       ├── network.py                         # bitcoin_network (mempool.space + blockstream.info canary)
│       ├── onchain_macro.py                   # onchain_macro (CoinMetrics, DeFiLlama, Alt.me, Yahoo, FRED CSV)
│       └── news.py                            # news_rss (6 official/market RSS/Atom feeds via stdlib XML)
└── tests/
    ├── conftest.py
    ├── fixtures/primary_bundle.json
    ├── test_collectors.py
    ├── test_crosscheck.py
    ├── test_fail_closed.py
    ├── test_hardening.py
    ├── test_mcp_server.py
    ├── test_neutrality.py
    ├── test_schema.py
    └── test_timefmt.py
```

---

## 3. Core Architecture & Contract Details

### 3.1 Seven Direct Spokes (`config/contract_v1.json`)
1. `binance_spot` (`data-api.binance.vision`): Spot price, L2 book bands (`book_bands`), closed `15m`/`1h`/`4h`/`1d` klines, SMA/EMA, Wilder RSI/ATR/ADX, 30d realized vol, rolling VWAP, Spot CVD (`15m`, `1h` from `15m` & `1h` bars, `4h`, `24h`, `7d`, `30d`), volume profiles (`vp24h`, `vp7d`, `vp30d` in `$100` bins), legacy hourly candle references (`h1_support_72b_usd`, `h1_resistance_72b_usd`), `15m` 8-bar absorption proxies.
2. `okx_market` (OKX Public v5 REST): Spot reference + L2 bands, `BTC-USDT-SWAP` ticker, OI + `4h`/`24h` deltas, funding + percentile, Perp CVD (`15m`, `1h` from `15m` & `1h` bars, `4h`, `24h`, `7d`, `30d` via `taker-volume-contract?unit=0`), L/S account ratio.
3. `deribit_options` (Deribit Public v2 JSON-RPC): `BTC-PERPETUAL`, DVOL + 1y percentile + IV-RV spread, options put/call OI, ATM IV, largest expiry.
4. `spot_venues` (Coinbase + Kraken Public APIs): Coinbase spot + 24h rolling 1h-candle premium vs Binance, Kraken `XBTUSD`.
5. `bitcoin_network` (`mempool.space` + `blockstream.info`): Fees, mempool backlog, difficulty adjustment, hashrate, dual tip height canary.
6. `onchain_macro`: CoinMetrics Community (`MVRV`, derived realized price, active addresses, issuance), DeFiLlama stablecoins, Alternative.me numeric Fear & Greed, Yahoo Finance (`DXY`, `US10Y`, `VIX`, `SPX`, `Gold` + 60d corr + 252d Z52), FRED public CSV (`DFII10`, `WALCL`, `WTREGEN`, `RRPONTSYD`, `BAMLH0A0HYM2`).
7. `news_rss`: `fed_press`, `sec_press`, `bitcoin_core`, `bitcoin_optech`, `cloudflare_status`, `coindesk_rss` parsed with Python stdlib XML; marked `NOT_VERIFIED_BY_COLLECTOR` and `verbatim_upstream_text: true`, with future-dated items separated (`news_future_cutoff_s = 300`, `news_recent_limit = 25`).

### 3.2 Freshness, Hashing, & Cross-Checks
- **Cadence `metric_max_age_h`:** `live_snapshot: 2.0`, `closed_15m: 1.5`, `closed_1h: 4.0`, `closed_4h: 10.0`, `closed_1d: 52.0`, `onchain_daily: 96.0`, `tradfi_bday: 120.0`, `weekly: 240.0`, `news_cycle: 2.0`; `future_skew_s: 600`.
- **Envelope Precedence:** `CONFLICT -> MISSING -> STALE -> OK`.
- **Deterministic Hashing:** `compute_content_hash` hashes normalized metrics excluding volatile clocks (`generated_at_*`, `age_h`). `pack_no` increments only when `content_hash` changes (`upstream_unchanged: false`).
- **5 Non-Blending Cross-Checks (`crosscheck.py`):** `spot_binance_vs_okx`, `spot_binance_vs_coinbase`, `spot_binance_vs_kraken`, `funding_okx_vs_deribit`, `spot_cvd_1h_15m_vs_1h`.

### 3.3 CLI, GitHub Actions, & Phase 2 MCP
- **CLI (`btc-packet-hub` / `python -m btc_packet_hub`):**
  - `build --out data/master_packet_v1.json`
  - `validate data/master_packet_v1.json`
  - `health data/master_packet_v1.json`
  - `get-metric data/master_packet_v1.json <key>`
- **GitHub Actions (`.github/workflows/build.yml`):** Runs on `ubuntu-latest` (Python `3.11`) on `cron: "41 * * * *"` (`:41 UTC` / `:41 SGT`) and `workflow_dispatch`, runs `pytest -v`, builds & validates `data/master_packet_v1.json`, and commits back to `main` if changed.
- **MCP (`mcp_server.py`):** Read-only `stdio` `FastMCP` (`ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)`) logging to `stderr`. Exposes `get_snapshot(section=None)`, `get_metric(key)`, `get_health()`, `list_metrics(section=None, prefix=None, status=None)`, plus resources `packet://master/v1` and `packet://master/v1/health`.

---

## 4. Known Scope Boundaries & Remediation Status (Updated 2026-12-25 UTC / SGT)

- **Contract Scale:** Expanded to **339 indexed metrics** (spot-relative multi-timeframe S/R zones, 24H/7D/30D volume profiles, depth-coverage guards, optional `derivs.cryptokeyhole.btc_model`).
- **OKX Full Depth (`derivs.py`):** Switched from `/api/v5/market/books?instId=BTC-USDT&sz=400` to `/api/v5/market/books-full?instId=BTC-USDT&sz=5000`, verified live at `32 OK / 0 missing / 0 conflict` across `±0.5%`, `±1%`, and `±2%`.
- **Spoke Health Rollup (`normalize.py`, `master_packet_v1.schema.json`):** Added `collection_status` (`OK|DEGRADED|OFFLINE`) and `completeness_status` (`COMPLETE|INCOMPLETE`) on `spokes.<name>`. Required metric gaps now downgrade `spokes.<name>.status` to `DEGRADED`; explicitly optional metrics (`derivs.cryptokeyhole.btc_model`, disabled `derivs.hyperliquid.*`) remain exempt.
- **CryptoKeyhole Diagnostics (`keyhole.py`):** Preserves backward-compatible `reason="invalid_model"` and adds machine-readable `reason_detail` (`dup_key`, `dup_price`, `bad_usd`, `pct_out_of_range`, `side_mismatch`, `distance_mismatch`, `aggregate_mismatch`, `bad_reference`, `timestamp_mismatch`, `schema_mismatch`). First live check identified `reason_detail="aggregate_mismatch"`. CryptoKeyhole remains an optional, best-effort, on-demand 15-minute expiry model.
- **Scheduling (`.github/workflows/build.yml`):** GitHub Actions `cron: "41 * * * *"` is best-effort (observed 7/38 hourly slots triggered over 38h 20m; job runtime 51–71s). Use an external scheduler triggering `workflow_dispatch` with a fine-grained PAT scoped strictly to `actions: write` on this repo for reliable hourly cadence.
- **Phase 3 Historical Queries (`get_history`):** Still future work beyond point-in-time `master_packet_v1.json` snapshots.
- **Remote Packet Support in MCP (Optional):** `PacketService` reads a local `master_packet_v1.json` file; optional remote HTTPS cache/sync remains future work.

### Advanced S/R phase 1

The Binance collector calls `levels.publish` for both searches. See [definitions](LEVELS.md).
For the controlled replay run `python -m pytest -v tests/test_levels.py`.
Inspect `list_metrics(prefix="structure.binance.sr.")`, then
`get_metric("structure.binance.sr.h1.nearest_above")`, `get_snapshot("structure")` and
`get_health()`. Check status, coverage and result before reading prices.

### Advanced S/R phase 2

Read [zones and replay](ZONES.md). Run `python -m pytest -v tests/test_zones.py`.
Use `history(raw, cutoff)` and `snapshot(tables, cutoff)` in `zones.py` to
reproduce frozen versions. Preserve the exact candle inputs and exclusive
UTC clock when comparing results. Check `complete` and `prior_missing_*`.

### Advanced S/R phase 3

Run `python -m pytest -v tests/test_interactions.py`. Compare
`structure.binance.sr.events.15m.coverage` and `.log` with the raw pre-open
catalog. See [row order and replay windows](INTERACTIONS.md).

### Advanced S/R phase 4

See [source links and packet joins](CONFLUENCE.md). Run the full tests and
check the embedded JavaScript, both copy buttons and old snapshots. A generic
synthetic bundle with independently generated timeframes intentionally
exercises conflicting extremes. The isolation test uses coherent intervals.

### Volume profile checks

Keep the existing 750 hourly Binance request. Production never runs
tools/profile_study.py. Read the [profile field definitions](PAPER.md#rolling-volume-profile-coverage)
before changing the grid, tie rules, anchor clocks or overlap semantics.
Run the full suite, validate the saved packet and check health. Compare
the three summary rows and raw JSON to the same PacketService structure
snapshot on mobile, including an older packet and incomplete history.
A healthy tick cannot fill a missing slot. Withhold links on partial zone
coverage without suppressing healthy rolling levels. Verify that node
lists, signed changes and anchor IDs survive normalization and indexing.
