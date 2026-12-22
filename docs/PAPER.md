# M1: BTC Master Data Packet Hub & MCP — Architecture & Contract Paper

**Document Type:** Technical Architecture & Specification Paper  
**System:** M1: BTC Master Data Packet Hub & MCP (`master_packet_v1`, v1.0.0)  
**Repository:** `https://github.com/aikeluargalee-tech/btc-master-data-packet-hub`  
**Live Viewer:** `https://aikeluargalee-tech.github.io/btc-master-data-packet-hub/`  
**Live JSON Feed:** `https://aikeluargalee-tech.github.io/btc-master-data-packet-hub/data/master_packet_v1.json`  
**Live JSON Schema:** `https://aikeluargalee-tech.github.io/btc-master-data-packet-hub/schema/master_packet_v1.schema.json`  
**Date:** 2026-12-22 UTC / 2026-12-22 SGT (UTC+8)  
**Author:** Aikeluargalee  

---

## Abstract

**M1: BTC Master Data Packet Hub & MCP** (`btc-master-data-packet-hub`) is a standalone, zero-API-key, pure Python 3 standard-library telemetry collector, normalizer, static GitHub Pages viewer, and read-only Model Context Protocol (MCP) facade for Bitcoin market, derivatives, network, on-chain, macro, and regulatory/technical RSS feeds. Designed as the canonical data packet backbone (`master_packet_v1`) for downstream analytical workflows and AI prompts, M1 separates *data acquisition and normalization* from *discretionary interpretation*. Every metric emitted by M1 is enclosed in a strict envelope recording value, unit, source, epistemic classification (`OBSERVED`, `DERIVED`, or `ESTIMATED`), dual `UTC` and `SGT (UTC+8)` timestamps, age in hours, and fail-closed health status (`OK`, `STALE`, `MISSING`, or `CONFLICT`). M1 prohibits silent vendor averaging, missing-value zero substitution, judgemental market labels inside telemetry, and dependence on external intermediate dashboard projects.

---

## 1. Purpose & Non-Negotiable Architectural Constraints

Quantitative and AI-assisted BTC analysis routinely degrades when data collection, cross-vendor reconciliation, timezone handling, and interpretive commentary are tangled inside ad-hoc scripts. M1 resolves this by establishing a deterministic, schema-validated telemetry layer governed by six invariant rules:

1. **100% Standalone Direct Collection (Zero Intermediate Dependencies):**
   M1 collects telemetry directly from public HTTPS primary APIs and RSS/Atom feeds with zero API keys and zero dependency on upstream dashboard repositories (`test_zero_upstream_project_dependencies` enforces absence of external intermediate project identifiers across runtime code, config, schema, CI, and UI).
2. **Pure Python 3 Stdlib Core Runtime:**
   `pyproject.toml` declares `requires-python = ">=3.11"` and `dependencies = []`. All HTTP fetches (`fetcher.py`), closed-bar technical indicators (`indicators.py`), XML/RSS parsing (`news.py`), schema assembly (`normalize.py`), cross-checks (`crosscheck.py`), neutrality scanning (`neutrality.py`), and CLI commands (`cli.py`) run strictly on the Python 3 standard library. Optional extras are isolated to `[project.optional-dependencies]` (`mcp = ["mcp>=1.9,<3"]` and `dev = ["pytest>=8", "jsonschema>=4.21"]`).
3. **Standardized Metric Envelope (`master_packet_v1`):**
   Every metric conforms to `$defs/metric_envelope` in `schema/master_packet_v1.schema.json`, carrying `value`, `unit`, `source`, `epistemic_class`, `as_of_utc`, `as_of_sgt`, `age_h`, and `status`, plus optional `scope`, `cadence`, `reason`, `notes`, and `verbatim_upstream_text`.
4. **Fail-Closed Semantics & Strict Non-Blending:**
   Multi-venue values (Binance, OKX, Deribit, Coinbase, Kraken; mempool.space vs Blockstream) are kept strictly separated in distinct keys (`non_blending_policy`). Missing or out-of-bounds values remain `null` (`MISSING` or `CONFLICT`) rather than defaulting to `0`, and stale metrics remain flagged `STALE`. Faults are isolated per spoke so unaffected spokes continue reporting `OK`.
5. **Zero Judgement Words in Telemetry:**
   M1 emits factual numbers and source-attributed headlines only. `neutrality.py` enforces zero directional/prescriptive terms across telemetry strings while preserving factual microstructure phrases (`taker buy`, `taker sell`) and verbatim RSS headlines marked `verbatim_upstream_text: true`.
6. **Mandatory Dual `UTC` and `SGT (UTC+8)` Timezone Pinning:**
   All machine and UI timestamps are explicitly pinned in `timefmt.py` (`UTC = dt.timezone.utc`, `SGT = dt.timezone(dt.timedelta(hours=8), name="SGT")`) and displayed in both `UTC` and `SGT` (`Asia/Singapore` / `UTC+8`). Generic OS/browser timezone labels and non-`UTC`/`SGT`/`MYT` zone abbreviations are forbidden.

---

## 2. System Architecture

M1 decouples automated collection, canonical validation, human copy-ready inspection, and agentic tool access:

```text
  Public HTTPS Primary Feeds (Zero API Keys)
  ├── Binance Vision Spot (data-api.binance.vision) ──┐
  ├── OKX Spot + Perpetual Swap & OI/Taker ───────────┼──► Collectors (src/btc_packet_hub/collectors/)
  ├── Deribit Perpetual, DVOL & Options Chain ────────┤         │
  ├── Coinbase & Kraken Spot Venues ──────────────────┤         ▼
  ├── mempool.space + blockstream.info Canaries ──────┤    indicators.py (closed-bar guard, CVD, VP, Wilder)
  ├── CoinMetrics, DeFiLlama, Alt.me, Yahoo, FRED ────┤         │
  └── 6 Official & Market RSS/Atom Feeds ─────────────┘         ▼
                                                           normalize.py + crosscheck.py + neutrality.py
                                                                │
                                 ┌──────────────────────────────┴──────────────────────────────┐
                                 ▼                                                             ▼
                 data/master_packet_v1.json                                     schema/master_packet_v1.schema.json
                 (pack_no, sha256 content_hash, 7 spokes, 177 metrics)          (JSON Schema Draft 2020-12)
                                 │
            ┌────────────────────┼────────────────────┐
            ▼                    ▼                    ▼
     GitHub Actions         index.html           btc_packet_hub.mcp_server
     cron ":41 * * * *"     Pages Static UI      Read-only stdio FastMCP
     + workflow_dispatch    Copy Data Packet     get_snapshot / get_metric /
                            & Copy JSON Buttons  get_health / list_metrics
```

---

## 3. Direct Collector Inventory (7 Spokes, 177 Metrics)

Verified against live direct build `pack_no = 5` (`2026-12-22 14:00:39 UTC / 2026-12-22 22:00:39 SGT`, `hub_status = "OK"`, `complete = true`, `gaps = []`, `content_hash = "sha256:ffca5b338f08..."`):

| Spoke Key | Upstream Primary Source(s) | Verified Live Count (`pack #5`) | Core Telemetry Scope |
| :--- | :--- | :---: | :--- |
| `binance_spot` | `data-api.binance.vision` | 72 | Spot price/L2 order book bands (`book_bands`), closed `15m`/`1h`/`4h`/`1d` klines, SMA/EMA, Wilder RSI/ATR/ADX, 30d realized vol, rolling VWAP, Spot CVD (`15m`, `1h` via `15m` & `1h` bars, `4h`, `24h`, `7d`, `30d`), volume profiles (`vp24h`, `vp7d`, `vp30d` in `$100` bins), 72-bar `1h` 7-bar swing levels (`h1_support_72b_usd`, `h1_resistance_72b_usd`), `15m` 8-bar absorption proxies. |
| `okx_market` | OKX Public v5 REST API | 25 | Spot reference + L2 bands, `BTC-USDT-SWAP` mark/last ticker, Open Interest + `4h` & `24h` OI deltas, funding rate + historical percentile, Perp CVD (`15m`, `1h` via `15m` & `1h` bars, `4h`, `24h`, `7d`, `30d` via `taker-volume-contract?unit=0`), Long/Short account ratio. |
| `deribit_options` | Deribit Public v2 JSON-RPC | 15 | `BTC-PERPETUAL` ticker/funding, DVOL 1D index + 1-year percentile + IV-RV spread, options aggregate put/call OI, put/call ratio, ATM implied volatility, largest expiry concentration. |
| `spot_venues` | Coinbase Exchange & Kraken Public APIs | 5 | Coinbase spot ticker + 1h-candle 24h rolling premium vs Binance; Kraken `XBTUSD` spot ticker & spread telemetry. |
| `bitcoin_network` | `mempool.space` & `blockstream.info` | 19 | Fee estimates, mempool transaction/vbyte backlog, difficulty adjustment progress, network hashrate, and Blockstream tip height dual canary. |
| `onchain_macro` | CoinMetrics Community, DeFiLlama, Alternative.me, Yahoo Finance, FRED CSV | 34 | CoinMetrics MVRV, derived realized price, active addresses, daily issuance; DeFiLlama total stablecoin cap; Alternative.me numeric Fear & Greed value only; Yahoo `DXY`, `US10Y`, `VIX`, `SPX`, `Gold` with 60d BTC correlation & 252d Z52; FRED public CSV series (`DFII10`, `WALCL`, `WTREGEN`, `RRPONTSYD`, `BAMLH0A0HYM2`). |
| `news_rss` | 6 Public RSS/Atom Feeds | 7 | `fed_press`, `sec_press`, `bitcoin_core`, `bitcoin_optech`, `cloudflare_status`, `coindesk_rss` parsed via Python stdlib XML; headlines flagged `NOT_VERIFIED_BY_COLLECTOR` and split from future-dated scheduled releases (`news_future_cutoff_s = 300`, `news_recent_limit = 25`). |

---

## 4. Microstructure & Closed-Bar Computations

All quantitative series in `src/btc_packet_hub/indicators.py` share deterministic stdlib implementations:

* **Closed-Bar Enforcement (`parse_binance_klines`):** Every candlestick fetch discards any unclosed in-flight candle where `close_ts > int(now_ts)`, preventing intra-bar indicator repainting.
* **Spot & Perp CVD Without Silent Blending:**
  * Spot CVD (`spot_cvd_btc` in `indicators.py`) accumulates closed-bar `taker_buy_base - taker_sell_base` denominated in BTC across Binance Vision closed klines (`15m`, `1h` computed from both `15m` and `1h` bars, `4h`, `24h`, `7d`, `30d`).
  * Perpetual CVD (`derivs.py`) queries OKX `taker-volume-contract?unit=0` across matching windows (`15m`, `1h` via `15m` & `1h` bars, `4h`, `24h`, `7d`, `30d`), remaining strictly separate from Binance spot CVD.
* **Volume Profile & Swing Structure:** `volume_profile` bins closed kline volume at `$100` increments over `24h`, `7d`, and `30d` windows (`vp24h`, `vp7d`, `vp30d`) to extract POC, VAH, and VAL. `swing_levels_7bar` derives objective `h1_support_72b_usd` and `h1_resistance_72b_usd` pivots across closed `1h` bars.
* **Technical & Macro Statistics:** Pure-Python `sma`, `ema`, `wilder_rsi`, `wilder_atr`, `wilder_adx`, `realized_vol_30d`, `rolling_vwap`, `absorption_proxies` (`15m` 8-bar), `percentile_rank`, `pearson_corr`, and `z_score_last`.

---

## 5. Contract (`master_packet_v1`), Fail-Closed Rules & Cross-Checks

### 5.1 Envelope & Status Precedence

In `src/btc_packet_hub/envelope.py`, `make_metric` evaluates status in strict fail-closed precedence:

$$\text{CONFLICT} \;\longrightarrow\; \text{MISSING} \;\longrightarrow\; \text{STALE} \;\longrightarrow\; \text{OK}$$

* `CONFLICT`: Set when domain bounds (`apply_domain_bounds` via `bounds_for_metric` in `normalize.py`) fail or a dual-source integrity contradiction is flagged.
* `MISSING`: Set when `value` is `None` or non-finite (`is_finite_number` / `num_or_none` in `timefmt.py`).
* `STALE`: Set when `age_h` exceeds the configured threshold in `config/contract_v1.json` (`live_snapshot: 2.0`, `closed_15m: 1.5`, `closed_1h: 4.0`, `closed_4h: 10.0`, `closed_1d: 52.0`, `onchain_daily: 96.0`, `tradfi_bday: 120.0`, `weekly: 240.0`, `news_cycle: 2.0`), or when a timestamp exceeds `future_skew_s = 600` seconds ahead of build time.

### 5.2 Deterministic Hashing & Pack Sequencing

`compute_content_hash` in `normalize.py` hashes normalized telemetry fields while excluding volatile packet-run timestamps, and `load_prior_meta` tracks:
* `pack_no`: Increments only when `content_hash` changes (`upstream_unchanged: false`) and renders in the JSON root and UI header as `Pack #`.
* `content_hash`: `sha256:...` digest of the semantic metric payload.
* `upstream_unchanged`, `last_data_change_utc`, `last_data_change_sgt`: Distinguishes an unchanged cached cadence tick from fresh underlying metric changes.

### 5.3 Non-Blending Cross-Checks

`src/btc_packet_hub/crosscheck.py` runs five deterministic reconciliation checks across independent feeds without merging values:
1. `spot_binance_vs_okx`
2. `spot_binance_vs_coinbase`
3. `spot_binance_vs_kraken`
4. `funding_okx_vs_deribit`
5. `spot_cvd_1h_15m_vs_1h`

Divergences beyond tolerance surface transparently under top-level `cross_checks` and `flags` while leaving primary venue numbers intact.

---

## 6. Operational Surfaces: CLI, Pages UI, CI & Read-Only MCP

### 6.1 Transport & Network Security Hardening (`fetcher.py`)

`validate_public_https_url` rejects non-HTTPS schemes, credentials in URLs, loopback/link-local/private hosts, and malformed destinations before opening sockets. HTTP fetches enforce `HTTP_TIMEOUT_S = 12`, `MAX_RESPONSE_BYTES = 8_000_000`, `MAX_ATTEMPTS = 3`, and bounded retries on `RETRYABLE_HTTP_CODES = {429, 500, 502, 503, 504}`. Files are persisted safely with `write_json_atomic`.

### 6.2 CLI & GitHub Actions Automation

* CLI entrypoint (`btc-packet-hub` / `python -m btc_packet_hub`):
  * `build --out data/master_packet_v1.json`
  * `validate data/master_packet_v1.json`
  * `health data/master_packet_v1.json`
  * `get-metric data/master_packet_v1.json <key>`
* `.github/workflows/build.yml`: Runs hourly (`cron: "41 * * * *"`) and manually (`workflow_dispatch`) to rebuild `data/master_packet_v1.json` and commit with rebase-and-retry handling (`contents: write`) for automatic GitHub Pages deployment (`index.html` + `.nojekyll`).
* Static Pages UI (`index.html`): Displays `Pack #`, dual `UTC`/`SGT` timestamps, per-spoke health counts, full metric catalog vs curated coverage line, and one-click `Copy data packet` and `Copy JSON` buttons for downstream AI prompt workflows.

### 6.3 Phase 2 Read-Only MCP Server (`mcp_server.py`)

`PacketService` and `build_mcp_server` expose read-only `stdio` `FastMCP` bindings annotated with `ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)`, logging diagnostics to `stderr` so `stdout` stays reserved strictly for JSON-RPC frames:
* Tools: `get_snapshot(section=None)`, `get_metric(key)`, `get_health()`, `list_metrics(section=None, prefix=None, status=None)`
* Resources: `packet://master/v1`, `packet://master/v1/health`

---

## 7. Verification Summary & Known Scope Boundaries

* **Automated Test Suite (`tests/`):** 25 tests across 8 modules (`test_collectors.py`, `test_crosscheck.py`, `test_fail_closed.py`, `test_hardening.py`, `test_mcp_server.py`, `test_neutrality.py`, `test_schema.py`, `test_timefmt.py`) pass cleanly under Python 3.11+ with `pytest` and Draft 2020-12 `jsonschema` validation, plus `node --check` on embedded viewer JavaScript.
* **Known Scope Boundaries (Current Release `v1.0.0`):**
  1. **No Longitudinal Time-Series Store (`get_history`):** M1 exposes point-in-time `master_packet_v1.json` snapshots; multi-month/multi-year historical query endpoints remain future Phase 3 work.
  2. **Optional MCP Extra:** `PacketService` runs in pure stdlib and is tested in-process by `test_mcp_server.py`; running the live `btc-packet-mcp` `stdio` server process requires installing the optional `mcp>=1.9,<3` dependency (`pip install -e ".[mcp]"`).
  3. **RSS Headline Grounding:** News entries are surfaced straight from official/market RSS feeds with `NOT_VERIFIED_BY_COLLECTOR` and `verbatim_upstream_text: true`; M1 does not independently verify editorial claims.
