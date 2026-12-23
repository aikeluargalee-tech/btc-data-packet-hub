# Binance BTCUSDT point references

Under `structure.binance.sr.`, `h1` uses the latest 72 completed hourly candles
and `d1` the latest 120 completed UTC days. These preserve the existing search
horizons within requests of 750 and 400. Use `spot_flow.binance.spot_usd` for the
collector's live reference and timestamp (build clock, no exchange tick time).
Prices are USDT, with existing USD labels retained on legacy fields.
S/R envelope times are the latest input close at whole-second precision.
Live comparisons also need the ticker acquired in this build. Closed freshness
limits are 4 and 52 hours respectively. A complete window can still be stale.

- `coverage` checks length, UTC alignment, duration, duplicates and continuity.
  Parser rejects malformed, nonfinite and inverted OHLC and prices outside
  0.01–100,000,000 per the hub price domain. Forming rows are excluded before
  second truncation. Invalid rows and contradictory duplicates conflict. Gaps, short history
  and absent feeds leave dependent values missing. `result` adds missing_spot.
  Only interpret [] as no match with complete result and acceptable status.
- `window_high/low` are raw maxima/minima, latest occurrence wins ties.
  `high_origin/low_origin` give open then close, each UTC then SGT.
  `spot_vs_high/low` compare the live reference to these points.
  `close` is the last completed price. Hourly `prior_high/low` use the preceding
  72 bars excluding that test candle. `close_vs_prior_high/low` compare the close
  to those boundaries. Exactly 72 bars support the current search but leave
  prior comparisons missing, requiring one additional bar.
- `pivot_high/low` contain chronological seven-bar centres equal to the respective
  maximum/minimum over three closed neighbours each side. Retain every tied
  centre for consistency with daily fractals. At most 66 hourly or 114 daily
  rows per side. Each row is [price, origin open UTC, open SGT, origin close UTC,
  close SGT, third right close UTC, third right close SGT].
- The same row layout applies to `nearest_above/below` (minimum absolute distance,
  latest tie) and `recent_above/below` (latest eligible), each zero or one row.
  Above uses highs > spot and below uses lows < spot. `at_high/low` contain
  equality. `crossed_high/low` contain highs below or lows above spot. These
  describe current position only. No break sequence, retest or role change is inferred.

## Compatibility

Legacy `h1_support_72b_usd` and `h1_resistance_72b_usd` search individual
lows/highs (24–72 bars) for nearest strict matches, falling back to window min/max.
Daily `d1_fractal_upper_usd` returns the latest eligible high or highest pivot,
lower the latest eligible low or null, floor the minimum pivot low or raw low.
Daily reference defaults to last close without a ticker. These scalars retain
bar-open times and may describe partial history. Treat only canonical results as
eligible. Null legacy upper/lower remain MISSING in counts. Only those with a
complete valid search and no eligible pivot have reason complete_empty_legacy_fractal
and are excluded from hub gaps. Canonical missing inputs still create gaps.
Older packets lack coverage evidence. The viewer annotates their legacy references
without modifying Copy JSON. Pack #7 at 2026-12-22 22:25:45 UTC / 2026-12-23
06:25:45 SGT recorded 49092.60 spot, 48253.04 legacy high and 48042.62 close.
The difference was +839.56. The packet alone cannot establish 72-bar coverage.
