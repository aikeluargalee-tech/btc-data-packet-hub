# AGENTS.md — M1: BTC Master Data Packet Hub & MCP

This repository (`btc-master-data-packet-hub`) is **M1: BTC Master Data Packet Hub & MCP** — a standalone, zero-API-key, pure Python 3 standard-library BTC telemetry collector, normalizer (`master_packet_v1`), static GitHub Pages viewer (`index.html`), and Phase 2 read-only `stdio` MCP facade.

Full handover details live in `docs/CODEX_HANDOVER.md` and `docs/PAPER.md`.

## Non-Negotiable Engineering Rules

1. **Zero Upstream Project Dependencies:**
   - M1 is a 100% standalone entity. Collect **only** from primary public HTTPS endpoints and RSS/Atom feeds with zero API keys.
   - Never add dependencies on external dashboard/protocol projects. `tests/test_neutrality.py::test_zero_upstream_project_dependencies` enforces this across the codebase.
2. **Pure Python 3 Stdlib Core Runtime (`requires-python = ">=3.11"`):**
   - `pyproject.toml` keeps `dependencies = []` empty for core collection, normalization, validation, and CLI.
   - Keep `mcp>=1.9,<3` and `pytest>=8` / `jsonschema>=4.21` strictly inside `[project.optional-dependencies]`.
   - `PacketService` in `src/btc_packet_hub/mcp_server.py` must remain testable in-memory without requiring the optional `mcp` package.
3. **Standardized Metric Envelope (`master_packet_v1`):**
   - Every metric must conform to `schema/master_packet_v1.schema.json` (`$defs/metric_envelope`): `value`, `unit`, `source`, `epistemic_class` (`OBSERVED | DERIVED | ESTIMATED`), `as_of_utc`, `as_of_sgt`, `age_h`, `status` (`OK | STALE | MISSING | CONFLICT`), plus optional `scope`, `cadence`, `reason`, `notes`, `verbatim_upstream_text`.
4. **Fail-Closed & Strict Non-Blending:**
   - Never silently average across venues (Binance, OKX, Deribit, Coinbase, Kraken) or network providers (`mempool.space` vs `blockstream.info`). Keep distinct keys and surface divergences via `cross_checks` and `flags`.
   - Never coerce missing or invalid values to `0`. Enforce `CONFLICT -> MISSING -> STALE -> OK` precedence in `envelope.py`.
   - Fault isolation: a failure in one spoke must not poison healthy spokes.
5. **Zero Judgement Words in Telemetry:**
   - Emit factual telemetry only (no directional or trading advice labels). `src/btc_packet_hub/neutrality.py` enforces this (exempting `taker buy` / `taker sell` compounds and `verbatim_upstream_text: true` RSS titles).
6. **Mandatory `UTC` and `SGT (UTC+8)` Timezones Only:**
   - Pin all Python/JS formatters explicitly to `UTC` and `SGT` (`Asia/Singapore` / `UTC+08:00`). Never introduce ambiguous machine-timezone labels or other timezone abbreviations.
7. **Security & Closed-Bar Discipline:**
   - All external HTTP requests must pass `validate_public_https_url` in `src/btc_packet_hub/fetcher.py` (HTTPS only, no credentials in URLs, no loopback/link-local/private hosts, bounded size and retries).
   - Closed-bar indicators in `src/btc_packet_hub/indicators.py` must discard any unclosed candle where `close_ts > int(now_ts)`.

## Verification Commands (Run After Any Change)

```bash
python -m pytest -v
python -m btc_packet_hub validate data/master_packet_v1.json
python -m btc_packet_hub health data/master_packet_v1.json
```

If editing `index.html`, also verify embedded JS syntax (e.g. `node --check` on extracted script).
