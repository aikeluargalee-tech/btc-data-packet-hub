# AGENTS.md — M1: BTC Master Data Packet Hub & MCP

This repository (`M1-btc-master-data-packet-hub`) is **M1: BTC Master Data Packet Hub & MCP** — a standalone, zero-API-key, pure Python 3 standard-library BTC telemetry collector, normalizer (`master_packet_v1`, 339 indexed metrics as of Pack #21+), static GitHub Pages viewer (`index.html`), and Phase 2 read-only `stdio` MCP facade.

Full architecture and history live in `docs/PAPER.md`, `docs/CODEX_HANDOVER.md`, `docs/ZONES.md`, `docs/LEVELS.md`, `docs/INTERACTIONS.md`, and `docs/CONFLUENCE.md`.

## Non-Negotiable Engineering Rules

1. **Zero Upstream Project Dependencies:**
   - Collect **only** from primary public HTTPS endpoints and RSS/Atom feeds with zero API keys.
   - `tests/test_neutrality.py::test_zero_upstream_project_dependencies` enforces zero references to external dashboard/protocol repos.
2. **Pure Python 3 Stdlib Core Runtime (`requires-python = ">=3.11"`):**
   - `pyproject.toml` keeps `dependencies = []` empty. Optional extras: `mcp = ["mcp>=1.12,<2"]`, `dev = ["pytest>=8", "jsonschema>=4.21"]`.
   - `PacketService` in `src/btc_packet_hub/mcp_server.py` must stay testable in-memory without `mcp`.
3. **Standardized Metric Envelope (`master_packet_v1`):**
   - Conform to `schema/master_packet_v1.schema.json` (`$defs/metric_envelope` and `$defs/spoke_health`).
   - Enforce `CONFLICT -> MISSING -> STALE -> OK` precedence in `envelope.py`.
   - `spokes.<name>` exposes `collection_status` (`OK|DEGRADED|OFFLINE`), `completeness_status` (`COMPLETE|INCOMPLETE`), and rolls up required metric gaps into `spokes.<name>.status` (`DEGRADED` when required metrics are `MISSING`/`STALE`/`CONFLICT`; explicitly optional metrics such as `derivs.cryptokeyhole.btc_model` and disabled `derivs.hyperliquid.*` remain exempt).
4. **Fail-Closed & Strict Non-Blending:**
   - Never silently average across venues or providers. Surface divergences via `cross_checks` and `flags`.
   - Require full bid and ask reach on each order-book band before reporting depth imbalance (OKX uses `/api/v5/market/books-full?instId=BTC-USDT&sz=5000`).
5. **Zero Judgement Words in Telemetry:**
   - Enforce via `src/btc_packet_hub/neutrality.py` (exempting `taker buy` / `taker sell` compounds and `verbatim_upstream_text: true` RSS titles).
6. **Mandatory `UTC` and `SGT (UTC+8)` Timezones Only:**
   - Pin all Python/JS formatters explicitly to `UTC` and `SGT` (`Asia/Singapore` / `UTC+08:00`). Never introduce ambiguous local timezone labels or other timezone abbreviations.
7. **Security, Closed-Bar, & Optional Model Discipline:**
   - All external HTTP requests pass `validate_public_https_url` (`fetcher.py`).
   - Closed-bar indicators discard unclosed candles (`close_ts > int(now_ts)`).
   - `src/btc_packet_hub/keyhole.py` (`derivs.cryptokeyhole.btc_model`) is an **optional, best-effort, on-demand 15-minute expiry** BTC perpetual OI model. On parse/validation failure, emit `reason="invalid_model"` plus machine-readable `reason_detail` (`dup_key`, `dup_price`, `bad_usd`, `pct_out_of_range`, `side_mismatch`, `distance_mismatch`, `aggregate_mismatch`, `bad_reference`, `timestamp_mismatch`, `schema_mismatch`) and never commit raw rejected payloads to git.
8. **Scheduling Note (`.github/workflows/build.yml`):**
   - GitHub Actions `cron: "41 * * * *"` is **best-effort** (observed 7/38 hourly slots triggered over 38h 20m). Production hourly cadence should invoke `workflow_dispatch` via an external scheduler with a fine-grained PAT scoped strictly to `actions: write` on this repo.

## Verification Commands

```bash
PYTHONPATH=src python -m pytest -q
PYTHONPATH=src python -m btc_packet_hub validate data/master_packet_v1.json
PYTHONPATH=src python -m btc_packet_hub health data/master_packet_v1.json
```
