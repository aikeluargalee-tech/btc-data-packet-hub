# P02.1 — BTC Data Packet Hub & MCP (`master_packet_v1`)

- **Repository:** https://github.com/aikeluargalee-tech/btc-data-packet-hub
- **GitHub Pages Viewer:** https://aikeluargalee-tech.github.io/btc-data-packet-hub/
- **Public JSON Feed:** https://aikeluargalee-tech.github.io/btc-data-packet-hub/data/master_packet_v1.json
- **Schedule:** Hourly GitHub Actions build at `:41 UTC` (`cron: "41 * * * *"`), staggered after upstream spokes.

Thin, read-only, pure-stdlib normalizer and optional read-only `stdio` MCP facade unifying:
- **P02** (`BTC-AI-Navigator` — `metrics.json`)
- **P17** (`btc-coinglass-snapshot` — `data/latest.json`)
- **P07** (`btc-news-radar` — `data/collector_status.json`, `data/source_health.json`, `data/latest_news.json`)
- **P03** (optional non-circular `BTC-GATE-Protocol` reference — `pack.json`, `metrics.json`)

## Non-Negotiable Rules
- **Zero upstream edits:** never modifies P02, P17, P07, or P03; never re-scrapes exchanges or stores API keys.
- **Strict non-blending:** vendors stay in separate namespaces (`nav`, `nav_cg`, `p17`, `p07`, `p03`); drift is checked only when scopes match and timestamps align.
- **Fail-closed:** missing values are `null` (`MISSING`), out-of-bounds values are `CONFLICT`, and healthy spokes still return `OK` if another spoke fails.
- **Content hash & `pack_no`:** `content_hash` (`sha256:...`) hashes normalized data excluding volatile clocks (`generated_at_*`, `age_h`). `pack_no` increments only when `content_hash` changes (`upstream_unchanged: false`).
- **Zero judgement words:** pure factual telemetry only (`bullish`, `bearish`, `buy`, `sell`, `verdict`, `long_buildup`, etc. excluded).
- **Timezone policy:** all timestamps use **UTC** and **SGT (`UTC+08:00`)** only.

## Quick Start (Phase 1 — Pure Python 3 Stdlib)
```powershell
python -m btc_packet_hub build --out data/master_packet_v1.json
python -m btc_packet_hub validate data/master_packet_v1.json
python -m btc_packet_hub health data/master_packet_v1.json
python -m btc_packet_hub get-metric data/master_packet_v1.json derivs.p17.oi_usd
pytest
```

Add `--no-p03` to omit the optional P03 reference spoke, or `--offline-dir tests/fixtures` to run offline.

## Quick Start (Phase 2 — Read-Only MCP Server)
Install the optional MCP SDK into an isolated virtual environment:
```powershell
python -m venv .venv
.venv\Scripts\pip install -e ".[mcp]"
```
MCP host configuration (`stdio` transport, stderr-only logging, `readOnlyHint: true`):
```json
{
  "mcpServers": {
    "btc-data-packet-hub": {
      "command": "C:\\Users\\aikel\\.gemini\\antigravity\\scratch\\btc-data-packet-hub\\.venv\\Scripts\\python.exe",
      "args": [
        "-m", "btc_packet_hub.mcp_server",
        "--packet", "C:\\Users\\aikel\\.gemini\\antigravity\\scratch\\btc-data-packet-hub\\data\\master_packet_v1.json"
      ]
    }
  }
}
```
Tools exposed: `get_snapshot(section?)`, `get_metric(key)`, `get_health()`, `list_metrics(section?, prefix?, status?)`.
Resources exposed: `packet://master/v1`, `packet://master/v1/health`.
