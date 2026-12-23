"""Replayable closed Binance BTCUSDT structural snapshots. Times are epoch seconds."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import NamedTuple
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from math import isfinite

from .confluence import publish_links
from .indicators import KlineBar, pivots, rolling_vwap, volume_profile, wilder_atr

DAY = 86400
WEEK = 7 * DAY
STEP = {"15m": 900, "1h": 3600, "4h": 14400, "1d": DAY, "1w": WEEK}
REQUEST = {"15m": 100, "1h": 750, "4h": 120, "1d": 400}
LOOKBACK = {"15m": 64, "1h": 72, "4h": 60, "1d": 120, "1w": 24}
PREFIX = "structure.binance.sr.zones."


def boundary(t, frame):
    t = int(t)
    offset = 4 * DAY if frame == "1w" else 0  # epoch Thursday
    return t - (t - offset) % STEP[frame]


def previous_month(t):
    end = datetime.fromtimestamp(t, timezone.utc).replace(day=1, hour=0, minute=0, second=0)
    return int((end - timedelta(days=1)).replace(day=1).timestamp()), int(end.timestamp())


def interval(table, start, end, step):
    """Require every slot. Never fill a hole with an older candle."""
    return [table[t] for t in range(start, end, step)] if all(
        t in table for t in range(start, end, step)) else []


def weeks(days, end):
    result = {}
    for start in range(end - 36 * WEEK, end, WEEK):
        rows = interval(days, start, start + WEEK, DAY)
        if rows:
            result[start] = KlineBar(start, start + WEEK - 1, rows[0].open,
                                     max(b.high for b in rows), min(b.low for b in rows),
                                     rows[-1].close, sum(b.volume for b in rows), sum(b.taker_buy_base for b in rows))
    return result


def history(raw, cutoff):
    """Keep the separate legacy series intact. Collapse equal slots and quarantine conflicting copies."""
    tables, quality = {}, []
    for frame, requested in REQUEST.items():
        step = STEP[frame]
        rows = raw.get("k" + frame)
        table, seen = {}, {}
        invalid = duplicates = 0
        for row in rows if isinstance(rows, list) else []:
            try:
                ms = int(row[0])
                if ms + step * 1000 > cutoff * 1000:
                    continue
                if ms < 0 or ms % (step * 1000):
                    raise ValueError
                t = ms // 1000
                if t in seen:
                    if seen[t] == row:
                        continue
                    duplicates += 1
                    table.pop(t, None)
                    continue
                seen[t] = row
                if int(row[6]) not in ((t + step) * 1000 - 1, (t + step - 1) * 1000):
                    raise ValueError
                o, h, low, c, v = (float(row[i]) for i in range(1, 6))
                taker = float(row[9])
                if not (0.01 <= low <= min(o, c) <= max(o, c) <= h <= 1e8
                        and all(isfinite(x) for x in (o, h, low, c, v)) and v >= 0 and isfinite(taker)):
                    raise ValueError
                table[t] = KlineBar(t, t + step - 1, o, h, low, c, v, taker)
            except (ValueError, TypeError, IndexError, KeyError, OverflowError):
                invalid += 1
        tables[frame] = table
        quality.append([frame, requested, len(table), invalid, duplicates])
    tables["1w"] = weeks(tables["1d"], boundary(cutoff, "1w"))
    quality.append(["1w", 36, len(tables["1w"]), 0, 0])
    for row in quality:
        frame = row[0]
        table, step = tables[frame], STEP[frame]
        end = boundary(cutoff, frame)
        start = end
        while start - step in table:
            start -= step
        row.extend([(end - start) // step, start, end, max(table) + step if table else None])
    return tables, quality


@dataclass(frozen=True)
class Point:
    frame: str
    method: str
    price: float
    origin: int
    start: int
    end: int
    ready: int

    @property
    def key(self):
        return f"{self.frame}/{self.method}/{self.origin}"

    def row(self):
        return [self.key, self.frame, self.method, self.price, self.origin,
                self.origin + STEP[self.frame], self.start, self.end, self.ready]


def ranges(points, frame, name, bars):
    step = STEP[frame]
    for side, choose in (("high", max), ("low", min)):
        price = choose(getattr(b, side) for b in bars)
        origin = next(b.open_ts for b in reversed(bars) if getattr(b, side) == price)
        end = bars[-1].open_ts + step
        points.append(Point(frame, name + "_" + side, price, origin, bars[0].open_ts, end, end))


def structural(tables, cutoff):
    points, missing, anchors = [], [], []
    for frame, count in LOOKBACK.items():
        step, end = STEP[frame], boundary(cutoff, frame)
        table = tables[frame]
        start = end - step * count
        window = interval(table, start, end, step)
        if not window:
            missing.append(frame + "/pivots")
        # A gap invalidates only seven-bar neighbourhoods that cross it.
        candidates = [
            table[t] for t in range(start, end, step) if t in table]
        for side in ("high", "low"):
            for i in pivots(candidates, side):
                b = candidates[i]
                if candidates[i+3].open_ts - candidates[i-3].open_ts != 6 * step:
                    continue
                ready = b.open_ts + 4 * step
                points.append(Point(frame, "pivot_" + side, getattr(b, side), b.open_ts,
                                    b.open_ts - 3 * step, ready, ready))
            occurrences = defaultdict(list)
            for b in candidates:
                occurrences[getattr(b, side)].append(b.open_ts)
            for price, hits in occurrences.items():
                if len(hits) >= 2:
                    for t in hits:
                        ready = max(hits[1], t) + step
                        points.append(Point(frame, "repeat_" + side, price, t, hits[0], ready, ready))

        specs = [(f"range{count}", start, end)]
        if frame in ("1d", "1w", "15m"):
            specs.append(("previous", end-step, end))
        if frame == "1d":
            specs.append(("month", *previous_month(end)))
        if frame == "4h":
            specs.append(("range20", end-20*step, end))
        if frame in ("4h", "1h"):
            specs += [("prior_" + name, a-step, z-step) for name, a, z in specs]
        for name, a, z in specs:
            bars = interval(table, a, z, step)
            if bars:
                ranges(points, frame, name, bars)
            else:
                missing.append(frame + "/" + name)

    end = boundary(cutoff, "1h")
    hours = tables["1h"]
    for count in (24, 168, 720):
        start = end - 3600 * count
        bars = interval(hours, start, end, 3600)
        profile = volume_profile(bars)
        if profile and 0 < profile["val"] <= profile["poc"] <= profile["vah"] <= 1e8:
            for key, price in profile.items():
                points.append(Point("1h", f"vp{count}_{key}", price, start, start, end, end))
        else:
            missing.append(f"vp{count}")
        if count > 24:
            vwap(points, missing, f"vwap{count}", bars, start, end)

    for side in ("high", "low"):
        choices = [p for p in points if p.frame == "1h" and p.method == "pivot_" + side]
        if not choices:
            anchors.append([side, "no_confirmed_pivot"])
            continue
        anchor = max(choices, key=lambda p: p.ready)
        bars = interval(hours, anchor.origin, end, 3600)
        name = "anchored_" + side
        vwap(points, missing, name, bars, anchor.origin, end)
        anchors.append([side, "missing" if name in missing else "available", anchor.key,
                        anchor.origin, anchor.ready, end, len(bars)])
    return points, missing, anchors


def vwap(points, missing, name, bars, start, end):
    price = rolling_vwap(bars, len(bars)) if bars else None
    if price is None or not 0.01 <= price <= 1e8:
        missing.append(name)
    else:
        points.append(Point("1h", name, price, start, start, end, end))


def cluster(points, width):
    groups = []
    for p in sorted(points, key=lambda p: (p.price, p.key)):
        if not groups or round(p.price - groups[-1][0].price, 2) > width:
            groups.append([])
        groups[-1].append(p)
    return groups


class Snapshot(NamedTuple):
    points: list[Point]
    zones: list
    missing: list[str]
    anchors: list
    volatility: list | None


def snapshot(tables, cutoff) -> Snapshot:
    """Recompute at a UTC quarter-hour boundary, even with later bars in tables."""
    cutoff = boundary(cutoff, "15m")
    points, missing, anchors = structural(tables, cutoff)
    end = boundary(cutoff, "1h")
    atr = wilder_atr(interval(tables["1h"], end - 15*3600, end, 3600), 14)
    if atr is None:
        return Snapshot(points, [], missing + ["atr14"], anchors, None)
    width = min(250.0, max(5.0, round(atr * 0.25, 2)))
    zones = []
    for group in cluster(points, width):
        keys = sorted(p.key for p in group)
        lo, hi = group[0].price, group[-1].price
        lineage = sha256("|".join(keys).encode()).hexdigest()[:20]
        version = sha256(str((group, width, cutoff)).encode()).hexdigest()[:20]
        zones.append([lineage, version, lo, hi, max(p.ready for p in group), cutoff, keys])
    return Snapshot(points, zones, missing, anchors, [atr, width, end-15*3600, end])


def rank(zones, spot):
    result = {"above": [], "below": [], "inside": []}
    for _, version, lo, hi, *_ in zones:
        side = "above" if spot < lo else "below" if spot > hi else "inside"
        result[side].append([version, round(max(lo-spot, spot-hi, 0), 2)])
    return {side: sorted(rows, key=lambda r: (r[1], r[0])) for side, rows in result.items()}


def changes(old, new):
    previous = {key: row[1] for row in old for key in row[6]}
    bounds = {row[1]: row[2:4] for row in old}
    return [[row[1], prior, *bounds[prior], *row[2:4]] for row in new
            for prior in sorted({previous[k] for k in row[6] if k in previous})
            if bounds[prior] != row[2:4]]


def context(bar, zones, frame):
    """Single closed observation against frozen, pre-open higher-frame evidence."""
    result = []
    for _, version, lo, hi, _, ts, keys in zones:
        if not any(STEP[k.split("/")[0]] > STEP[frame] for k in keys):
            continue
        if bar.high >= lo and bar.low <= hi:
            result.append([version, ts, lo, hi, bar.open_ts, bar.high, bar.low, bar.close,
                           "above" if bar.close > hi else "below" if bar.close < lo else "inside", keys])
    return result


def publish_zones(put, raw, now, spot, bad_tick):
    cutoff = boundary(int(now), "15m")
    tables, quality = history(raw, cutoff)
    points, zones, missing, anchors, volatility = snapshot(tables, cutoff)
    error = "invalid_or_duplicate_slot" if any(r[3] or r[4] for r in quality) else None
    publish_links(put, tables, points, zones, cutoff, error, bool(volatility))

    def emit(name, value, note, *, estimated=False, live=False, issue=error, ts=cutoff,
             cadence="closed_15m"):
        put("structure", PREFIX + name, value, "rows",
            "derived:BTCUSDT.klines(15m,1h,4h,1d)." + name + ("+ticker/price" if live else ""),
            "ESTIMATED" if estimated else "DERIVED", ts, cadence,
            conflict_reason=issue or ("invalid_spot" if live and bad_tick else None),
            notes=[note, "Times are UTC epoch seconds, ends exclusive. Check coverage and missing."])

    emit("coverage", quality, "Frame, requested, valid, invalid, duplicate, contiguous, start, end, latest end")
    for frame, _, _, invalid, duplicate, length, start, end, latest in quality:
        emit("history_" + frame, [length, start, end] if length else None,
             f"Contiguous bars, start, end. Required for pivots: {LOOKBACK[frame]}",
             issue="invalid_or_duplicate_slot" if invalid or duplicate else None,
             ts=latest, cadence="weekly" if frame == "1w" else "closed_" + frame)
    emit("missing", missing, "Unavailable methods. Other rows are partial when nonempty.")
    emit("complete", None if missing or error else ["complete"], "All structural windows and selected anchors available")
    for side, state, *details in anchors:
        emit("anchor_" + side, None if state == "missing" else details,
             "Selected pivot ID, start, confirmation, end, count. Empty if no pivot")
    emit("anchors", anchors, "Side, availability, pivot ID, start, confirmation, end, bars")
    emit("points", [p.row() for p in points], "ID, frame, method, USDT, origin, origin end, start, end, ready",
         estimated=True)
    weekly = []
    for p in points:
        if p.frame == "1w":
            side = p.method.split("_")[-1]
            days = interval(tables["1d"], p.origin, p.origin + WEEK, DAY)
            weekly.append([p.key, [d.open_ts for d in days if getattr(d, side) == p.price]])
    emit("weekly_origins", weekly, "Weekly point ID, daily opens matching that extreme")
    emit("volatility", volatility, "1h ATR14, maximum span USDT, start, end")
    emit("bounds", zones if volatility else None,
         "Lineage, version, low, high USDT, latest contributor ready, version effective, point IDs",
         estimated=True)
    old = snapshot(tables, cutoff - 900)
    emit("previous", old.zones if old.volatility else None, "Previous quarter, same layout as bounds",
         estimated=True)
    emit("changes", changes(old.zones, zones) if volatility and old.volatility else None,
         "Current version, previous quarter version, previous low/high, current low/high USDT",
         estimated=True)
    for frame in ("15m", "1h"):
        t = boundary(cutoff, frame) - STEP[frame]
        bar = tables[frame].get(t)
        frozen = old if frame == "15m" else snapshot(tables, t)
        emit("context_" + frame, context(bar, frozen.zones, frame) if bar and frozen.volatility else None,
             "Higher-frame overlap: prior version, effective, low/high, bar open time, high/low/close USDT, close side, IDs",
             estimated=True, ts=t+STEP[frame], cadence="closed_" + frame)
        emit("prior_missing_" + frame, frozen.missing, "Unavailable methods at test candle open")
    distances = rank(zones, spot) if spot and volatility else {}
    for side in ("above", "below", "inside"):
        emit(side, distances.get(side), "Version, absolute edge distance USDT from spot_flow.binance.spot_usd",
             estimated=True, live=True)
