"""Trace Binance extremes to common candle slots without counting votes."""
from collections import defaultdict

FINER = {"1w": "1d", "1d": "4h", "4h": "1h", "1h": "15m"}
PREFIX = "structure.binance.sr.confluence."


def sources(points, tables):
    """Group exact side/price/interval matches. Never assume a single print."""
    from .zones import STEP, interval

    groups = defaultdict(list)
    for p in points:
        if p.method.startswith(("anchored", "vwap", "vp")):
            groups[("related", p.start, p.end, "volume", p.price)].append(p.key)
            continue
        side = p.method.split("_")[-1]
        frame, t = p.frame, p.origin
        state = "resolved_slot"
        while frame in FINER:
            finer = FINER[frame]
            rows = interval(tables[finer], t, t+STEP[frame], STEP[finer])
            matches = [b for b in rows if getattr(b, side) == p.price]
            if not rows:
                state = "uncertain_coverage"
                break
            extreme = max if side == "high" else min
            if extreme(getattr(b, side) for b in rows) != p.price:
                state = "inconsistent_extreme"
                break
            if len(matches) != 1:
                state = "uncertain_tie"
                break
            frame, t = finer, matches[0].open_ts
        groups[(state, t, t+STEP[frame], side, p.price)].append(p.key)
    return [[*key, sorted(ids)] for key, ids in sorted(groups.items())]


def publish_links(put, tables, points, zones, cutoff, conflict, available):
    from .zones import STEP, boundary

    by_id = {p.key: p for p in points}
    links = [[z[1], sources([by_id[k] for k in z[6]], tables)] for z in zones]
    inconsistent = any(row[0] == "inconsistent_extreme" for _, groups in links for row in groups)
    put("structure", PREFIX+"sources", links if available else None, "rows",
        "derived:BTCUSDT.klines+sr.zones.points", "ESTIMATED", cutoff, "closed_15m",
        conflict_reason=conflict or ("inconsistent_extreme" if inconsistent else None),
        notes=["Version, groups of resolution, start, exclusive end, side, USDT, point IDs",
               "UTC seconds. Shared candle slots and related volume inputs are not independent."])
    for frame, step in STEP.items():
        end = boundary(cutoff, frame)
        bar = tables[frame].get(end-step)
        put("structure", PREFIX+"close_"+frame, bar.close if bar else None, "USDT",
            f"BTCUSDT.klines({frame})" if frame != "1w" else "derived:BTCUSDT.klines(1d).week",
            "OBSERVED" if frame != "1w" else "DERIVED", end if bar else None,
            "weekly" if frame == "1w" else "closed_"+frame,
            notes=["Latest required completed slot, timestamp at exclusive boundary."])


def publish_trace(put, frame, rows, ended, events, frozen, tables, end, error, available):
    """Keep the latest retained overlap inspectable even after its version expires."""
    event = next((e for e in reversed(events) if set(e[5]) & {"above", "below", "inside"}), None)
    value = []
    if event:
        t, _, version, lo, hi = event[:5]
        state = frozen(t)
        zone = next(z for z in state.zones if z[1] == version)
        keys = set(zone[6])
        points = [p for p in state.points if p.key in keys]
        summary = next((row for row in rows + ended if len(row) > 8 and row[2:4] == [lo, hi]
                        and row[4] <= t < row[5] and row[17] == t), None)
        value = [event, zone, [p.row() for p in points], sources(points, tables), summary, state.missing]
    put("structure", PREFIX+"trace_"+frame, value if available else None, "rows",
        "derived:BTCUSDT.klines+sr.events."+frame, "ESTIMATED", end,
        "weekly" if frame == "1w" else "closed_"+frame, conflict_reason=error,
        notes=["Latest retained overlap: log row, frozen bounds, points, source groups, episode if retained, missing",
               "Historical evidence only. UTC seconds. Read frame coverage for omissions."])
