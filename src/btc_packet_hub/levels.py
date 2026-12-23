"""Closed BTCUSDT point evidence. No inference of retests from a ticker."""
from .indicators import KlineBar, pivots
from .timefmt import to_iso_sgt, to_iso_utc


def position(price, point):
    if price is None or point is None:
        return "unknown"
    return "above" if price > point else "below" if price < point else "at"


def coverage(bars, n, step, invalid):
    window = bars[-n:]
    if any(t < 0 or not window or t >= window[0].open_ts for t in invalid):
        return "invalid_bar"
    if not window:
        return "missing_feed"
    if any(b.open_ts % step or b.close_ts != b.open_ts + step - 1 for b in window):
        return "invalid_interval"
    gaps = [b.open_ts - a.open_ts for a, b in zip(window, window[1:])]
    if 0 in gaps:
        return "duplicate"
    if any(g != step for g in gaps):
        return "gap"
    return "complete" if len(window) == n else "short"


def times(ts):
    return [to_iso_utc(ts), to_iso_sgt(ts)]


def publish(put, metrics, bars: list[KlineBar], invalid, frame, spot, bad_tick):
    hourly = frame == "h1"
    n, step, interval = (72, 3600, "1h") if hourly else (120, 86400, "1d")
    prefix = f"structure.binance.sr.{frame}."
    window = bars[-n:]
    state = coverage(bars, n, step, invalid)
    complete = state == "complete"
    conflict = state if state in ("invalid_bar", "invalid_interval", "duplicate") else None
    ts = window[-1].close_ts if window else None
    source = f"derived:klines({interval}).last_{n}"
    ref = "Reference spot_flow.binance.spot_usd at collector time"
    columns = "Rows: USDT, origin open UTC/SGT, origin close UTC/SGT, confirmation close UTC/SGT"

    def emit(key, value, unit="state", *, live=False, notes=(), error=conflict):
        if live and bad_tick:
            error = error or "invalid_spot"
        put("structure", prefix + key, value, unit,
            source + "." + key + ("+ticker/price" if live else ""),
            "DERIVED", ts, "closed_" + interval, conflict_reason=error,
            notes=list(notes) + ([ref] if live else []))

    emit("coverage", state, notes=[f"{len(window)} parsed of {n} required"])
    emit("result", state if not complete else "missing_spot" if spot is None else "complete",
         live=True, notes=["Complete search: [] means no match on that side"])
    emit("close", window[-1].close if window and not conflict else None, "USDT")
    for side, direction, crossed, extreme in (
        ("high", "above", "below", max), ("low", "below", "above", min)
    ):
        prices = [getattr(b, side) for b in window]
        boundary = extreme(prices) if complete else None
        emit("window_" + side, boundary, "USDT")
        origin = next((b for b in reversed(window) if getattr(b, side) == boundary), None)
        emit(side + "_origin", times(origin.open_ts) + times(origin.close_ts) if origin else None,
             "timestamps", notes=["Latest occurrence open UTC/SGT, close UTC/SGT"])
        emit("spot_vs_" + side, position(spot, boundary) if spot and complete else None, live=True)
        if hourly:
            prior_state = coverage(bars, n + 1, step, invalid)
            prior = (extreme(getattr(b, side) for b in bars[-n-1:-1])
                     if prior_state == "complete" else None)
            prior_error = prior_state if prior_state in ("duplicate", "invalid_bar", "invalid_interval") else None
            emit("prior_" + side, prior, "USDT", notes=["Excludes test bar", prior_state], error=prior_error)
            emit("close_vs_prior_" + side, position(window[-1].close, prior) if prior else None,
                 error=prior_error)

        rows = [[prices[i], *times(window[i].open_ts), *times(window[i].close_ts),
                 *times(window[i + 3].close_ts)] for i in pivots(window, side)]
        emit("pivot_" + side, rows if complete else None, "rows", notes=[columns, "7-bar chronological"])
        ready = complete and spot is not None
        eligible = [r for r in reversed(rows) if position(r[0], spot) == direction]
        nearest = sorted(eligible, key=lambda r: abs(r[0] - spot))[:1]
        for key, matches in (
            ("nearest_" + direction, nearest),
            ("recent_" + direction, eligible[:1]),
            ("crossed_" + side, [r for r in rows if position(r[0], spot) == crossed]),
            ("at_" + side, [r for r in rows if r[0] == spot]),
        ):
            emit(key, matches if ready else None, "rows", live=True,
                 notes=[columns, "7-bar pivots; live position only, no retest inference"])

        legacy = ("h1_resistance_72b_usd" if side == "high" else "h1_support_72b_usd") if hourly else (
            "d1_fractal_upper_usd" if side == "high" else "d1_fractal_lower_usd")
        env = metrics["structure.binance." + legacy]
        method = "nearest candle extreme or window fallback" if hourly else "latest eligible pivot; upper may fall back"
        env["notes"] = [f"Legacy {method}, {len(window)} bars, coverage {state}",
                        f"spot {position(spot, env['value'])} reference; see {prefix}nearest_{direction}"]
        if not hourly and ready and env["status"] == "MISSING" and not eligible:
            env["reason"] = "complete_empty_legacy_fractal"
