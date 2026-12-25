"""Bounded, deterministic observations of frozen Binance zones."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache
from statistics import median

from .confluence import publish_trace
from .indicators import wilder_atr
from .zones import STEP, boundary, history, interval, snapshot

PREFIX = "structure.binance.sr.events."
LIMIT = {"15m": 32, "1h": 8, "4h": 6, "1d": 5, "1w": 3}
FAILURE = 8
HORIZON = 3
LOG = 48


def side(price, lo, hi):
    return 1 if price > hi else -1 if price < lo else 0


@dataclass
class Episode:
    zone: list
    start: int
    prior: list = field(default_factory=list)
    visits: int = 0
    rejects: int = 0
    breaks: int = 0
    retests: int = 0
    failures: int = 0
    closes: list = field(default_factory=lambda: [0, 0, 0])
    volume: float = 0
    penetration: float | None = None
    first: int | None = None
    last: int | None = None
    touching: bool = False
    left: bool = False
    approach: int = 0
    direction: int = 0
    broken: int | None = None
    held: bool = False
    rejected: bool = False
    pending: list = field(default_factory=list)
    reactions: list = field(default_factory=list)
    uncertain: int = 0
    skipped: int = 0

    def observe(self, bar, prev, step, atr, version):
        _, _, lo, hi, *_ = self.zone
        t = bar.open_ts
        before = side(prev.close, lo, hi) if prev else None
        opened, closed = side(bar.open, lo, hi), side(bar.close, lo, hi)
        hit = bar.low <= hi and bar.high >= lo
        span = bar.low < lo and bar.high > hi
        gap = before and opened == -before
        flags = []
        elapsed = None
        depth = None
        reaction = None
        self.closes[closed+1] += 1
        if self.pending and self.pending[0][0] == t:
            _, direction, basis, scale = self.pending.pop(0)
            reaction = round(direction * (bar.close-basis) / scale, 6)
            self.reactions.append(reaction)
            flags.append("reaction")
        if hit:
            self.first = self.first or t
            self.last = t
            self.volume += bar.volume
            if not self.touching:
                self.visits += 1
                self.rejected = False
                self.approach = before or 0
                self.left |= t == self.start
                flags.append("visit")
                if before and atr and atr > 0 and not gap and not span:
                    self.pending.append((t+step*HORIZON, before, bar.close, atr))
                else:
                    self.skipped += 1
            flags.append(("below", "inside", "above")[closed+1])
            if self.approach:
                depth = round(max(0, bar.high-hi if self.approach < 0 else lo-bar.low), 8)
                self.penetration = max(self.penetration or 0, depth)
                if depth and closed == self.approach:
                    flags.append("wick_return")
            if opened and closed and opened != closed:
                flags.append("body_cross")
        if not before and hit and not self.touching:
            flags.append("unknown_side")
        if hit and closed and closed == self.approach and not self.rejected and not gap:
            self.rejects += 1
            self.rejected = True
            flags.append("rejection")
        if gap or span:
            flags.append("gap_unresolved" if gap else "span_unresolved")
            self.uncertain += 1
            self.direction = self.approach = 0
            self.broken = None
            self.held = False
        else:
            if self.broken is not None:
                age = (t - self.broken) // step
                if closed == -self.direction:
                    elapsed = age
                    if age <= FAILURE:
                        self.failures += 1
                        flags.append("failed_break")
                    else:
                        flags.append("return")
                    self.broken = None
                    self.approach = 0  # A return closes this sequence, without a second breach.
                    self.direction = 0
                    self.held = False
                elif (hit and not self.touching and before == closed == self.direction
                      and opened == self.direction and age > 0):
                    self.retests += 1
                    if not self.held:
                        flags.append("role_reversal")
                    self.held = True
                    flags.append("retest")
                    elapsed = age
            if hit and closed and self.approach:
                if closed == -self.approach and self.broken is None:
                    self.direction, self.broken, self.held = closed, t, False
                    self.breaks += 1
                    flags.append("break")
                    self.approach = 0
        self.touching = hit
        if flags:
            return [t, t+step, version, lo, hi, flags, before, bar.open, bar.high, bar.low,
                    bar.close, bar.volume, depth, elapsed, elapsed*step if elapsed else None,
                    atr, reaction]

    def row(self, version, end, reason):
        _, initial, lo, hi, *_ = self.zone
        return [version, initial, lo, hi, self.start, end, reason, self.prior,
                self.visits, self.rejects, self.breaks, self.retests, self.failures,
                *self.closes, self.first, self.last, self.left, self.touching,
                self.penetration, round(self.volume, 8), len(self.reactions),
                median(self.reactions) if self.reactions else None, len(self.pending),
                self.skipped, self.uncertain, self.broken, self.direction, self.held]


def align(active, zones, t):
    """Only carry one-to-one shared sources with identical frozen geometry."""
    owner = {key: i for i, (old, _) in enumerate(active) for key in old[6]}
    parents = [sorted({owner[k] for k in z[6] if k in owner}) for z in zones]
    children = Counter(i for indices in parents for i in indices)
    carried, result = set(), []
    for z, indices in zip(zones, parents):
        if len(indices) == 1:
            i = indices[0]
            old, episode = active[i]
            shared = set(episode.zone[6]).intersection(old[6], z[6])
            sufficient = 2 * len(shared) >= max(len(episode.zone[6]), len(old[6]), len(z[6]))
            if children[i] == 1 and old[2:4] == z[2:4] and sufficient:
                carried.add(i)
                result.append((z, episode))
                continue
        prior = [active[i][0][1] for i in indices]
        result.append((z, Episode(z, t, prior)))
    ended = [(old, ep) for i, (old, ep) in enumerate(active) if i not in carried]
    return result, ended


def replay(tables, frame, cutoff, get_snapshot, *, start=None):
    step = STEP[frame]
    end = boundary(cutoff, frame)
    if start is None:
        start = end - LIMIT[frame]*step
    count = (end - start) // step
    table = tables[frame]
    active, retired, events, unavailable, partial = [], [], [], [], []
    for t in range(start, end, step):
        bar = table.get(t)
        state = get_snapshot(t) if bar else None
        if not state or not state.volatility:
            unavailable.append([t, "bar" if not bar else "warmup"])
            retired.extend(ep.row(z[1], t, "interrupted") for z, ep in active if ep.visits)
            active = []
            continue
        if state.missing:
            partial.append([t, state.missing])
        active, ended = align(active, state.zones, t)
        retired.extend(ep.row(z[1], t, "changed") for z, ep in ended if ep.visits)
        atr = wilder_atr(interval(table, t-15*step, t, step), 14)
        for z, ep in active:
            event = ep.observe(bar, table.get(t-step), step, atr, z[1])
            if event:
                events.append(event)
    current = get_snapshot(boundary(cutoff, "15m"))
    active, ended = align(active, current.zones, end)
    retired.extend(ep.row(z[1], end, "changed") for z, ep in ended if ep.visits)
    rows = [ep.row(z[1], end, "active") if ep.start < end else
            [z[1], None, z[2], z[3], None, end, "untested", ep.prior] for z, ep in active]
    coverage = [start, end, count, count-len(unavailable), unavailable,
                partial, max(0, len(events)-LOG), max(0, len(retired)-LOG)]
    return coverage, rows, retired[-LOG:], events[-LOG:]


def publish_events(put, raw, now):
    cutoff = boundary(int(now), "15m")
    tables, quality = history(raw, cutoff)
    conflict = "invalid_or_duplicate_slot" if any(row[3] or row[4] for row in quality) else None

    @lru_cache(maxsize=64)
    def frozen(t):
        return snapshot(tables, t)

    for frame in LIMIT:
        coverage, rows, retired, events = replay(tables, frame, cutoff, frozen)
        publish_trace(put, frame, rows, retired, events, frozen, tables, coverage[1], conflict, coverage[3])
        for name, value in (("coverage", coverage), ("current", rows),
                            ("ended", retired), ("log", events)):
            if name != "coverage" and (not coverage[3] or (name == "current" and not frozen(cutoff).volatility)):
                value = None
            put("structure", PREFIX + frame + "." + name, value, "rows",
                f"derived:BTCUSDT.klines({frame})+sr.zones.pre_open", "ESTIMATED",
                cutoff if name == "current" else coverage[1],
                "closed_15m" if name == "current" else "weekly" if frame == "1w" else "closed_"+frame,
                conflict_reason=conflict, notes=["UTC epoch seconds, exclusive ends. See docs/INTERACTIONS.md",
                                                "Window only. Check coverage for omitted slots and partial inputs."])
