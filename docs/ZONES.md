# Binance BTCUSDT structural zones

Phase 2 adds `structure.binance.sr.zones.` to the existing structure section.
Use Copy JSON or the metric explorer for full rows. In read-only PacketService
call `list_metrics(prefix="structure.binance.sr.zones.")`, then
`get_metric("structure.binance.sr.zones.bounds")`. Join rows by ID.
All prices and absolute distances are USDT. Volume is Binance base BTC.
UTC epoch seconds in rows can be formatted with `timefmt.to_iso_utc` and
`to_iso_sgt`. Metric envelopes carry both clocks. Spot and collector observation
time come from `spot_flow.binance.spot_usd`. The ticker provides no trade time.

## Cutoffs and completeness

`zones.history(raw, cutoff)` indexes aligned OHLC rows independently of legacy
indicator input policy. A Binance bar ending at 12:59:59.999 UTC becomes eligible
at 13:00:00 UTC (21:00:00 SGT). A second-precision final second is accepted
for compatibility, with the same exclusive boundary. Require the fixed collector
clock to reach open + interval. Exclude forming bars, reject nonfinite prices,
inverted OHLC, prices outside 0.01 to 100 million, negative/nonfinite volume,
invalid durations and all copies of contradictory slots. Equal repeats count once. No new requests.

| Frame | Requested cap | Swing and raw range | Other boundaries |
|---|---:|---:|---|
| 15m | 100 | 64 | Last completed wick high and low |
| 1h | 750 | 72 | Prior 72, volume windows and confirmed anchors |
| 4h | 120 | 60 | 20 plus prior 20 and 60 |
| 1d | 400 | 120 | Previous UTC day and previous calendar month |
| 1w | up to 36 derived | 24 | Previous Monday-to-Monday UTC week |

The local window covers 16 hours and allows replay before the latest hourly
bar. Twenty-four weeks cover roughly half a year within the daily budget.
The other horizons reuse existing lookbacks. Weekly OHLC uses seven contiguous
daily slots from Monday 00:00 UTC (08:00 SGT). No partial week, current month
or monthly pivot. Previous ranges exclude the latest test candle. Tied range
extremes use the last occurrence. `weekly_origins` maps weekly point IDs to
daily opens matching the extreme, including ties.

`coverage` rows give frame, requested cap, usable closed unique bars, invalid
and duplicate counts, contiguous suffix count, suffix start, expected end and
latest valid end. `history_*` envelopes date each suffix from its own latest
source boundary. Missing terminal slots make the required window unavailable
even inside the normal age allowance. `missing` lists incomplete methods.
Read `complete` first. It is MISSING for incomplete windows, CONFLICT on
invalid or contradictory slots. Remaining valid neighbourhoods and rankings may
be partial. A missing volatility input suppresses all zone bounds and ranks.
Empty rankings count as a complete search only with complete coverage, valid
spot and acceptable status. `prior_missing_*` applies separately to context.
Legacy VWAP estimates retain their existing coverage rules. The nine published
volume profile fields now require [exact hourly windows](PAPER.md#rolling-volume-profile-coverage).

## Point evidence

`points` rows contain ID, frame, method, price, origin open, origin end,
input start, exclusive end, first eligible time. IDs encode frame/method/open.
The same candle can contribute to several methods. These are references,
not independent votes. For aggregates, origin is the first input bar, except
that range highs and lows use the actual extreme. For chronological replay,
use each frozen snapshot and its own membership. Never backdate membership
from the final packet.

* A seven-slot pivot must equal the neighbourhood high/low with three contiguous
  bars on both sides. All tied centres are distinct events. Each is confirmed
  only at the exclusive end of its third right bar. Exact repeated same-side
  prices retain each contributing candle. The first two become available
  together at the second close, later matches at their own close.
* `vp24`, `vp168`, `vp720` require exactly those contiguous hourly slots.
  The existing profile distributes each candle's BTC evenly over touched
  100 USDT bins. POC is the largest-volume bin midpoint (lower wins ties).
  Expand to 70% by adjacent populated volume, upward on ties. VAL and VAH
  are outer edges. These are candle approximations, without trade-level data.
* `vwap168`, `vwap720` and `anchored_high/low` use
  sum((high + low + close) / 3 × BTC) / sum(BTC), rounded to cents.
  Zero total volume is unavailable. Each side anchors to the latest confirmed
  hourly pivot in 72 slots, including its origin candle. `anchors` records side,
  state, selected ID, origin, confirmation, end and usable full count.
  No confirmed pivot yields an empty `anchor_high/low`. A selected anchor
  with a gap or unusable volume remains identified and the dependent metric
  is missing. No substitution.

## Frozen versions and live projection

`snapshot(tables, cutoff)` floors to the completed UTC quarter hour and reads
only windows ending by that boundary. Replay from the same retained inputs at
each desired cutoff. Compare coverage when the left edge truncates history.
The hourly 14-period Wilder ATR seed uses 15 contiguous bars, taking the mean
of max(high-low, abs(high-previous close), abs(low-previous close)) over 14
transitions. Use this fixed seed to avoid dependency on older retrieval length.
`volatility` gives ATR, maximum span, start and end. Span is 0.25 × ATR
clamped to 5–250 USDT, with Python round to cents. This engineering default
keeps clusters local, limits outlier expansion and avoids collapsing tolerance
in flat periods. It has no predictive calibration.

Sort by price then point ID. Admit each point only while its cent-rounded
distance from the first point is at most the span. Bounds are actual min/max,
including singleton points. The mixed source catalog and zones are ESTIMATED
because they include candle-derived profile approximations.
`bounds` rows give membership lineage, frozen version, lower, upper, latest
member eligibility, effective evaluation boundary and sorted contributing IDs.
Lineage is a digest of membership. Each quarter-hour evaluation freezes a
version including full point evidence, tolerance and cutoff. That exact
version first exists at the evaluation boundary, even if its individual inputs
were known earlier. This is not the lifetime inception of an equivalent price.
`previous` retains the preceding quarter-hour bounds. `changes` links versions
sharing at least one member whose bounds changed, including split/merge links.
Disjoint memberships are distinct. There is no persisted historical archive.

`above`, `below`, `inside` rows give version and absolute distance to the
nearest edge, zero inside including equality. Sort by distance then version.
Only these rows use live spot. `context_15m` and `context_1h` show overlaps
of the last closed bar with versions containing a higher-frame contributor
frozen at that bar's open. Rows contain version, cutoff, low/high bounds, bar
open time, high, low, close, close position and contributing IDs. They do not
classify sequences, breaks, visits or retests.
