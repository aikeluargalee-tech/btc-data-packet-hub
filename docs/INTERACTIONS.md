# Closed Binance BTCUSDT interactions

Read `structure.binance.sr.events.{15m,1h,4h,1d,1w}.` via Copy JSON,
explorer or PacketService. Each frame is independent. Never sum frames.
All times are UTC epoch seconds, render with timefmt.to_iso_utc and
to_iso_sgt. Bars use open and exclusive end. Prices are USDT, volume base BTC.
Evidence is ESTIMATED because [source zones](ZONES.md) include profile estimates.

## Replay contract

Rebuild from scratch at the collector's completed quarter hour. At each test
bar open, construct the zone catalog at that instant, including the then
available ATR, anchors and window membership. Never test a forming bar or
any of the pivot's formation bars against that pivot. No ticker in replay.
Cache shared cutoffs for this build only. The standard bounded windows are
32 quarters, 8 hours, 6 four-hour bars, 5 days and 3 weeks respectively.
These cover several hourly builds and fit the existing 100 quarter-hour and
750 hourly inputs including ATR warm-up. Historical snapshots can lack some
methods, especially 15m and 30d inputs at older cutoffs. Use coverage before
interpreting counts. The optional explicit replay start permits fixed-prefix
comparisons. Rebuilding does not append observations. A sliding left edge
can censor earlier visits and change window totals. No persistent archive,
lifetime counts or continuous alerts.

A version is sampled at each frame's bar open. Carry a frozen episode across
version changes only with identical bounds, one-to-one source overlap and
at least half of each initial, preceding and new membership shared across
all three. Splits, merges and material changes end the old episode and link
the new one to possible prior versions without transferring counts. No common
source means no inferred relationship. A missing test bar or unavailable
hourly ATR ends continuity. Compare current membership only after replay.
An untested current version has no measured zero. Frame sampling cannot
resolve intervening changes at finer cadences.

## Observations

* Inclusive high-low overlap begins a visit. Require one entirely nonoverlapping
  closed bar to separate visits. Count every overlapping bar's volume once.
  First and last overlap flags indicate potentially censored edges. A previous
  completed close strictly outside supplies approach. Missing or inside prior
  close leaves approach unresolved. An inside close includes equality.
* A close back on the approach side counts one rejection per visit.
  Penetration beyond the opposite edge is max(0, high-upper) from below,
  max(0, lower-low) from above. A wick return can coexist with unresolved
  ordering. Strictly spanning both edges or opening across the whole zone
  from the preceding close clears directional state. Record OHLC and close
  position, without inferring a walk-through or using finer bars to resolve it.
* A resolved visit closing on the opposite side establishes a breach.
  A subsequent distinct visit opening, approaching and closing on the new
  side records a retest and the first such hold marks role reversal.
  A close through the opposite boundary within eight subsequent frame bars
  records a failed break with elapsed bars and seconds, later a return.
  The same return cannot also initiate a reverse breach. Eight bars cover
  two hours at the finest cadence and align with the hourly replay budget.
* For a known approach without a gap or span, use the frame's 14 true-range
  Wilder seed on 15 completed bars before first overlap. Reaction is
  approach sign × (close three bars later minus first overlap close) / ATR.
  Positive means displacement back toward the approach side. Three bars
  match the pivot right-hand horizon. Require positive ATR and uninterrupted
  observation of the episode through that close. Pending or unavailable
  samples never enter the median. A measured zero is retained.

## Serialized row order

* `coverage` contains start, end, requested and evaluated slots, skipped
  [open, bar or warmup] rows, partial [open, unavailable methods] rows,
  omitted log and omitted ended counts. All windows have finite left edges.
  No evaluated slots yields MISSING results. Invalid or duplicate input
  signals CONFLICT. See zones.history_* for underlying freshness.
* `current` and `ended` rows contain version at join, first sampled version,
  lower, upper, observed start, end, state, possible predecessor versions,
  visits, rejections, breaches, retests, failed breaks, below/inside/above
  close counts, first/last touch opens, left/right overlap flags, max penetration,
  overlap BTC, reaction count, median ATR units, pending and ineligible counts,
  unresolved count, outstanding breach open, direction and held flag.
  Untested rows stop after predecessor versions. Ended retains the last 48
  touched episodes. Changed and interrupted rows are censored. Null penetration
  or median indicates no measurement.
* `log` retains the last 48 event rows per frame in chronological order.
  Fields are bar open, exclusive end, pre-open version, lower, upper, flags,
  preceding side, open/high/low/close, BTC, penetration, elapsed bars, elapsed
  seconds, pre-open ATR, matured reaction. Sides are -1 below, 0 inside or
  unresolved direction, +1 above. Null preceding side means missing evidence.
  A reaction is emitted at maturity without rewriting the visit. Close counts
  also include noninteracting bars. The log cap bounds packet growth independently
  of summary counts.
