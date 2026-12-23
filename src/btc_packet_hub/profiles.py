"""Exact hourly Binance BTCUSDT windows for the published volume references."""
from math import isfinite

from .indicators import distribution
from .zones import LOOKBACK, STEP, boundary, history, interval

HOUR = 3600
WINDOWS = ((24, "vp24h"), (168, "vp7d"), (720, "vp30d"))


def hourly_slots(raw, end):
    """Deduplicate exact observations locally. Leave S/R input policy intact."""
    unique, repeats, conflicts = {}, {}, set()
    for row in raw if isinstance(raw, list) else []:
        if not isinstance(row, (list, tuple)) or not row:
            continue
        try:
            ms = int(row[0])
        except (TypeError, ValueError, OverflowError):
            continue
        if ms < 0 or ms % (HOUR * 1000) or ms >= end * 1000:
            continue
        t = ms // 1000
        if t not in unique:
            unique[t] = row
        elif unique[t] == row:
            repeats[t] = repeats.get(t, 0) + 1
        else:
            conflicts.add(t)
    # Reuse the same aligned OHLC, duration, finite and nonnegative volume checks.
    tables, _ = history({"k1h": [row for t, row in unique.items() if t not in conflicts]}, end)
    table = tables["1h"]
    invalid = unique.keys() - table.keys() - conflicts
    return table, repeats, conflicts, invalid


METHOD = "binance_hourly_uniform_v1"
DETAIL = "structure.binance.profile."


def nodes(grid):
    """Positive interior plateaus only. Contrast is relative to the larger bin."""
    result = []
    if not grid.levels:
        return result
    bins = grid.bins
    i, end = min(bins), max(bins)
    while i <= end:
        v = bins.get(i, 0.0)
        first = i
        i += 1
        while i <= end and bins.get(i, 0.0) == v:
            i += 1
        left, right = bins.get(first-1, 0.0), bins.get(i, 0.0)
        if min(left, v, right) <= 0:
            continue
        if max(left, right) <= 0.8 * v:
            kind = "HVN"
        elif v <= 0.8 * min(left, right):
            kind = "LVN"
        else:
            continue
        lo, hi = first * grid.width, i * grid.width
        btc = v * (i-first)
        result.append([kind, lo, hi, (lo+hi)/2, btc, btc/grid.allocated_btc,
                       lo <= grid.levels["poc"] < hi])
    return result


def publish_detail(put, tag, grid, start, end, timestamp, reason, error, *, empty_frame=None):
    key = DETAIL + tag + "."
    stats = None
    if grid:
        stats = [METHOD, start, end, HOUR, grid.width, grid.target, grid.input_btc,
                 grid.allocated_btc, grid.allocated_btc-grid.input_btc, grid.area_btc,
                 grid.area_btc/grid.allocated_btc if grid.allocated_btc else None]
    for name, value, note in (
        ("stats", stats, "Method, UTC start/end exclusive, step seconds, width USDT, target fraction, "
         "input/allocated/residual/area BTC, achieved fraction"),
        ("bins", grid.rows() if grid else None, "Lower/upper USDT, BTC, fraction, allocation state"),
        ("nodes", nodes(grid) if grid and grid.levels else None,
         "Kind, lower/upper/mid USDT, BTC, fraction, contains POC. Window in key"),
    ):
        put("structure", key+name, [] if empty_frame else value, "rows", f"derived:klines(1h).{tag}.{name}",
            "DERIVED", timestamp, "closed_"+(empty_frame or "1h"), scope="binance_btcusdt_closed_utc",
            conflict_reason=error, missing_reason=reason,
            notes=[note, "Candle-based approximation. Individual trades at each price unknown."])


def window(inputs, start, end):
    """Evaluate just [start, end). No later observation can repair this slice."""
    table, repeats, conflicts, invalid = inputs
    slots = range(start, end, HOUR)
    usable = [t for t in slots if t in table]
    reason = error = grid = None
    if conflicts.intersection(slots):
        error = "contradictory_hour"
    elif invalid.intersection(slots):
        error = "invalid_hour"
    elif len(usable) != len(slots):
        earliest = min(table, default=end)
        if end - HOUR not in table:
            reason = "missing_latest_hour"
        elif any(t not in table for t in slots if t > earliest):
            reason = "hourly_gap"
        else:
            reason = "short_history"
    else:
        bars = interval(table, start, end, HOUR)
        try:
            if not isfinite(sum(b.volume for b in bars)):
                raise ValueError("invalid_total_volume")
            grid = distribution(bars)
            if not grid.levels:
                reason = "zero_total_volume"
            elif grid.levels["val"] <= 0:
                grid = None
                error = "volume_profile_ordering_violation"
        except ValueError as exc:
            error = str(exc)
    coverage = [len(slots), len(usable), usable[0] if usable else None,
                usable[-1]+HOUR if usable else None, end, HOUR,
                sum(repeats.get(t, 0) for t in slots),
                sum(table[t].volume == 0 for t in usable), error or reason or "complete"]
    return grid, coverage, reason, error


def migration(put, inputs, tag, count, end, current):
    rows = []
    for lag in range(24, -1, -1):
        stop = end - lag*HOUR
        grid, cov, _, _ = current if not lag else window(inputs, stop-count*HOUR, stop)
        poc = grid.levels["poc"] if grid and grid.levels else None
        rows.append([stop, poc, cov[1], cov[-1]])
    key = DETAIL + tag + "."
    source = "derived:klines(1h)." + tag + "." + METHOD
    ts = current[1][3]
    put("structure", key+"history", rows, "rows", source, "DERIVED", ts, "closed_1h",
        conflict_reason=current[3], notes=[
            "UTC exclusive end, POC USDT, usable hours, result. Each row uses the same rolling length."])
    for lag in (1, 24):
        earlier, now = rows[-1-lag], rows[-1]
        problems = [r[3] for r in (now, earlier) if r[1] is None]
        conflict = next((p for p in problems if p not in
                         {"short_history", "missing_latest_hour", "hourly_gap", "zero_total_volume"}), None)
        result = None
        if not problems:
            move = now[1]-earlier[1]
            result = [earlier[0], now[0], earlier[1], now[1], move, 100*move/earlier[1],
                      int(round(move/current[0].width))]
        put("structure", key+f"move_{lag}h", result, "rows", source, "DERIVED", ts,
            "closed_1h", conflict_reason=conflict, missing_reason=problems[0] if problems else None,
            notes=["UTC ends earlier/current, POC earlier/current USDT, signed USDT, percent, bins"])


def anchored(put, inputs, end, metrics):
    """Use Task 1 point IDs as published. No fallback to a shorter history."""
    sr = "structure.binance.sr.zones."
    points = metrics[sr+"points"]["value"] or []
    for frame in ("4h", "1d"):
        history_env = metrics[sr+"history_"+frame]
        frame_end = boundary(end, frame)
        for side in ("high", "low"):
            tag = "anchor_" + frame + "_" + side
            key = DETAIL + tag + "."
            candidates = [p for p in points if p[1] == frame and p[2] == "pivot_"+side
                          and p[8] <= frame_end]
            anchor = max(candidates, key=lambda p: (p[8], p[4]), default=None)
            source = f"derived:klines(1h)+{sr}points.{frame}.{side}"
            history_row = history_env["value"]
            reason = error = grid = None
            start = anchor[4] if anchor else None
            cov = None
            if anchor:
                grid, cov, reason, error = window(inputs, start, end)
            # A newer origin cannot be excluded across a hole after this pivot.
            needed_start = anchor[6] if anchor else frame_end - LOOKBACK[frame]*STEP[frame]
            if history_env["status"] == "CONFLICT":
                error = "anchor_history_conflict"
            elif not history_row or history_row[1] > needed_start:
                reason = "anchor_history_incomplete"
            elif not anchor:
                reason = "no_confirmed_pivot"
            if error or reason not in (None, "zero_total_volume"):
                grid = None
            state = error or reason or "complete"
            meta = [frame, side, anchor[0] if anchor else None, anchor[3] if anchor else None,
                    start, anchor[8] if anchor else None, end, HOUR, cov, state]
            ts = cov[3] if cov else None
            observed = max(frame_end, ts or 0) if history_row else None
            put("structure", key+"anchor", meta, "rows", source, "DERIVED",
                observed, "closed_"+frame, conflict_reason=error,
                notes=["Frame, side, pivot ID, USDT, open/start, confirmation, requested end, "
                       "step seconds, hourly coverage, result. UTC ends exclusive."])
            levels = grid.levels if grid else None
            # No pivot in a complete search is a valid empty set of profiles.
            empty = reason == "no_confirmed_pivot" and not error
            prices = [levels[k] for k in ("poc", "vah", "val")] if levels else None
            put("structure", key+"levels", [] if empty else prices, "rows", source, "DERIVED",
                frame_end if empty else ts, "closed_"+frame if empty else "closed_1h",
                conflict_reason=error, missing_reason=reason, notes=["POC, VAH, VAL USDT. See sibling anchor."])
            publish_detail(put, tag, grid, start, end, frame_end if empty else ts, reason, error,
                           empty_frame=frame if empty else None)


def publish_profiles(put, raw, now, metrics):
    end = boundary(int(now), "1h")
    inputs = hourly_slots(raw, end)
    table = inputs[0]
    latest = max(table) + HOUR if table else None
    for count, tag in WINDOWS:
        start = end - count * HOUR
        current = window(inputs, start, end)
        grid, coverage, reason, error = current
        profile = grid.levels if grid else None
        migration(put, inputs, tag, count, end, current)
        prefix = "structure.binance." + tag + "_"
        source = "derived:klines(1h)." + tag + "_"
        put("structure", prefix+"coverage", coverage, "rows", source+"coverage",
            "DERIVED", latest, "closed_1h", scope="binance_btcusdt_closed_utc",
            conflict_reason=error, notes=[
                "Expected, usable, first open, last end, requested end, step, identical repeats, zero bars, result",
                "UTC epoch seconds, ends exclusive. Freshness uses last valid input end."])
        publish_detail(put, tag, grid, start, end, coverage[3], reason, error)
        for level in ("poc", "vah", "val"):
            put("structure", prefix+level+"_usd", profile[level] if profile else None,
                "USD", source+level, "DERIVED", coverage[3], "closed_1h",
                scope="binance_btcusdt_closed_utc", conflict_reason=error, missing_reason=reason,
                notes=[f"{coverage[1]}/{count} closed 1h bars, see {prefix}coverage"])
    anchored(put, inputs, end, metrics)
