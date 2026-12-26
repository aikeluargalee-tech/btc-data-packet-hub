# M1 — BTC Master Data Packet Hub & MCP (`master_packet_v1`)

- **Repository:** https://github.com/aikeluargalee-tech/M1-btc-master-data-packet-hub
- **GitHub Pages Viewer:** https://aikeluargalee-tech.github.io/M1-btc-master-data-packet-hub/
- **Public JSON Feed:** https://aikeluargalee-tech.github.io/M1-btc-master-data-packet-hub/data/master_packet_v1.json
- **Public Schema:** https://aikeluargalee-tech.github.io/M1-btc-master-data-packet-hub/schema/master_packet_v1.schema.json
- **Architecture Paper:** [docs/PAPER.md](docs/PAPER.md)
- **Schedule:** Hourly GitHub Actions build at `:41 UTC` (`:41 SGT`), plus manual `workflow_dispatch`.

**100% standalone, zero-API-key, pure Python 3 stdlib** canonical BTC telemetry hub and read-only `stdio` MCP server. Collects directly from primary public endpoints with **zero upstream project dependencies**:
- **Spot & Structure (`binance_spot`, `spot_venues`):** Binance Vision (`15m`, `1h`, `4h`, `1d` closed UTC klines, L2 depth, multi-timeframe Spot CVD `15m` / `1h` / `4h` / `24h` / `7d` / `30d`, `24h` / `7d` / `30d` Volume Profiles, VWAPs, 7-bar fractals, `15m` flow/absorption proxies), Coinbase (`BTC-USD` + 24h rolling premium), Kraken (`XBTUSD`), OKX (`BTC-USDT` + L2 depth).
- **Derivatives & Options (`okx_market`, `deribit_options`):** OKX `BTC-USDT-SWAP` (OI, 4h/24h OI deltas, funding + 90d percentile, basis, long/short ratio, multi-timeframe Perp CVD `15m` / `1h` / `4h` / `24h` / `7d` / `30d`), Deribit (`BTC-PERPETUAL`, DVOL + percentile, IV-RV spread, 25d wing skew, put/call OI, max pain).
- **Bitcoin Network (`bitcoin_network`):** `mempool.space` + `blockstream.info` (fees, mempool, difficulty retarget, hashrate, dual-provider chain-split tip canary).
- **On-Chain & Macro (`onchain_macro`):** CoinMetrics Community (`MVRV`, derived realised price, active addresses, issuance), DeFiLlama Stablecoins, Alternative.me Fear & Greed (numeric only), Yahoo Finance (`DXY`, `US10Y`, `VIX`, `SPX`, 60d BTC-SPX corr, 252d BTC/Gold Z52), and optional FRED public CSV (`DFII10`, `WALCL`, `WTREGEN`, `RRPONTSYD`, `HY OAS`, `ECB DFR`).
- **News (`news_rss`):** Direct public T1/T2 RSS/Atom feeds (Federal Reserve, SEC, Bitcoin Core, Bitcoin Optech, Cloudflare Status, CoinDesk) parsed via stdlib XML with `NOT_VERIFIED_BY_COLLECTOR` and future-scheduled item separation.

## Non-Negotiable Rules
- **Zero upstream project dependencies:** collects directly from primary public endpoints with zero API keys.
- **Strict non-blending:** venues and providers stay in separate namespaces (`binance`, `okx`, `deribit`, `coinbase`, `kraken`, `coinmetrics`, `defillama`, `yahoo`, `fred`, `mempool`, `blockstream`, `rss`); drift is checked only when scopes match and timestamps align.
- **Fail-closed:** missing values are `null` (`MISSING`), out-of-bounds values are `CONFLICT`, and healthy sources still return `OK` if another source fails.
- **Content hash & `pack_no`:** `content_hash` (`sha256:...`) hashes normalized data excluding volatile clocks (`generated_at_*`, `age_h`). `pack_no` increments only when `content_hash` changes (`upstream_unchanged: false`).
- **Zero judgement words:** pure factual telemetry only (`bullish`, `bearish`, `buy`, `sell`, `verdict`, `long_buildup`, etc. excluded).
- **Timezone policy:** all timestamps use **UTC** and **SGT (`UTC+08:00`)** only.

## Quick Start (CLI — Pure Python 3 Stdlib)
```powershell
python -m btc_packet_hub build --out data/master_packet_v1.json
python -m btc_packet_hub validate data/master_packet_v1.json
python -m btc_packet_hub health data/master_packet_v1.json
python -m btc_packet_hub get-metric data/master_packet_v1.json spot_flow.binance.spot_cvd_1h_btc
pytest
```

## Quick Start (Phase 2 — Read-Only MCP Server)
```powershell
python -m venv .venv
.venv\Scripts\pip install -e ".[mcp]"
```
Tools exposed: `get_snapshot(section?)`, `get_metric(key)`, `get_health()`, `list_metrics(section?, prefix?, status?)`.
Resources exposed: `packet://master/v1`, `packet://master/v1/health`.

### Binance hourly and daily point levels

Search the explorer for `structure.binance.sr.`. Read coverage and result first.
`h1.nearest_above` and `h1.nearest_below` show confirmed pivots strictly on each side
of the ticker. An empty list in a complete search means no match in that window.
Legacy resistance can be below spot. [Definitions and compatibility](docs/LEVELS.md).

### Five-timeframe zone evidence

Find `structure.binance.sr.zones.` in the explorer or Copy JSON. Check
`complete` and `missing`, then join `above`, `inside` or `below` to `bounds`
by version and `points` by source ID. [Definitions and replay](docs/ZONES.md).

### Closed zone interactions

Use Copy JSON or search for `structure.binance.sr.events.`. Read frame coverage
before visits, close counts and retests. [Definitions and limits](docs/INTERACTIONS.md).

### Mobile S/R summary and read-only queries

The viewer and Copy data packet show nearby Binance zones, completed closes
and dated interactions. Select **Inspect S/R evidence** to expand source rows.
[Field guide and four PacketService examples](docs/CONFLUENCE.md).

### Binance volume profiles

The viewer and **Copy data packet** show 24H, 7D and 30D POC, VAH and VAL,
closed hourly coverage, signed POC changes, confirmed pivot profiles and
selected nodes and S/R links. BTC volume is estimated within each candle.
See [field definitions and replay](docs/PAPER.md#rolling-volume-profile-coverage).
Use **Copy JSON** for all bins. Example read-only PacketService calls follow.

```python
service.list_metrics(prefix="structure.binance.profile.")
service.get_metric("structure.binance.profile.vp24h.nodes")
service.get_snapshot("structure")
service.get_health()
```

[Optional BTC liquidation exposure](docs/PAPER.md#optional-btc-liquidation-exposure-disabled)
is disabled pending source verification. Its MISSING marker remains visible
in JSON and MCP even when required hub health is OK.
