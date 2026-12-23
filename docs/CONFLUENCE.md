# Reading Binance S/R evidence

The Pages summary and Copy data packet share one renderer. It shows all
containing zones and the nearest zone on each side by edge distance, with
the number omitted. Up to three point references per selected zone are
shown. Inspect S/R evidence filters the explorer. Expand individual lists
for exact row order or use Copy JSON for the whole unmodified packet.
Older snapshots lack coverage evidence and keep their legacy labels.

The ticker is observed at the build clock. Closed comparisons use exclusive
period ends. A live change across a current boundary compared with the latest
15m close is positional evidence only. The first daily reference with distinct
hourly and four-hour close positions is shown as a comparison to current
bounds. This cannot date a breach. Only pre-open replay can do that.
The historical rows show the latest retained overlap per frame, plus the
latest retained break, wick and retest when present. No displayed retest
does not establish that none ever occurred. Partial windows and omitted rows
are reported separately. All prices are Binance BTCUSDT in USDT.

## Packet joins

Use prefix `structure.binance.sr.confluence.`. As elsewhere, numeric times
are UTC seconds. The viewer shows UTC and SGT (UTC+8). Read metric status,
`zones.complete`, `zones.history_*` and event coverage before interpreting
any retained evidence. A confirmed prior-month boundary can remain valid
long after its origin. Freshness depends on the required input windows,
not the age of the extreme. The five `close_*` envelopes require the
immediately preceding complete 15m, 1h, 4h, 1d or 1w slot. Missing slots
remain missing whatever the spot timestamp.

* `sources` rows contain [zone version, groups]. Each group contains
  [resolution, start, exclusive end, side, price, point IDs]. Join the IDs
  to [points](ZONES.md) for method, source timeframe and confirmation.
  For each high or low, descend from the origin through complete nested
  UTC slots (week, day, 4h, 1h, 15m) while a unique matching extreme exists.
  Equal price, side and resulting slot share a group across methods and
  frames. Disjoint slots are distinct source observations. No trade-level
  independence is asserted. `resolved_slot` ends at 15m. A tie or missing
  finer coverage retains the coarser slot marked `uncertain_tie` or
  `uncertain_coverage`. Inconsistent complete extremes flag CONFLICT in
  current sources. Weekly ties remain traceable via `zones.weekly_origins`.
  Volume profile and VWAP use the original input interval and `related`.
  Never sum these references as votes.
* `trace_15m`, `trace_1h`, `trace_4h`, `trace_1d`, `trace_1w` contain
  [retained overlap event, frozen zone, point rows, source groups, matching
  episode or null, unavailable methods at open]. See [interaction fields](INTERACTIONS.md).
  An empty list indicates no retained overlap in evaluated coverage.
  These are historical versions, even when price is nearby now. Reactions
  and counts stay separate across frames.

## Read-only PacketService

Run with PYTHONPATH=src from the repository root, setting PACKET to a local
candidate file. No optional MCP dependency is required for this check.

```python
import os
from pathlib import Path
from btc_packet_hub.mcp_server import PacketService
path = Path(os.environ["PACKET"]).resolve()
service = PacketService(path, allow_dir=path.parent)
print(service.list_metrics(section="structure", prefix="structure.binance.sr."))
print(service.get_metric("structure.binance.sr.confluence.trace_15m"))
print(service.get_snapshot(section="structure")["data"]["structure.binance.sr.zones.bounds"])
print(service.get_health())
```
