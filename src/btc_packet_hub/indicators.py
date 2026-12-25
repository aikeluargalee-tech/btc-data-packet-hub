"""Pure Python 3 stdlib deterministic technical, flow, volume-profile, and option math."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Sequence


@dataclass(frozen=True, slots=True)
class KlineBar:
    open_ts: int
    close_ts: int
    open: float
    high: float
    low: float
    close: float
    volume: float
    taker_buy_base: float


def parse_binance_klines(raw: Any, now_ts: float, *, step=None, invalid: list[int] | None = None) -> list[KlineBar]:
    """Parse Binance Vision klines and strictly exclude forming bars (close_ts > now_ts)."""
    if not isinstance(raw, list):
        return []
    bars = {}
    conflicts = set()
    for row in raw:
        start = -1
        try:
            start, end = int(row[0]), int(row[6])
            boundary = start + step * 1000 if step else (end // 1000 + 1) * 1000
            if boundary > now_ts * 1000:
                continue
            if start % 1000 or (step and start % (step*1000)) or end not in (boundary-1, boundary-1000):
                raise ValueError
            bar = KlineBar(start // 1000, end // 1000, *(float(row[i]) for i in (1, 2, 3, 4, 5, 9)))
            if not (0.01 <= bar.low <= min(bar.open, bar.close)
                    <= max(bar.open, bar.close) <= bar.high <= 1e8
                    and math.isfinite(bar.volume) and math.isfinite(bar.taker_buy_base)):
                raise ValueError
        except (ValueError, TypeError, IndexError, KeyError, OverflowError):
            if invalid is not None:
                invalid.append(start // 1000)
            continue
        if start in bars and bars[start] != bar:
            conflicts.add(start)
            if invalid is not None:
                invalid.append(start // 1000)
        bars[start] = bar
    return [bars[t] for t in sorted(bars.keys() - conflicts)]


def sma(values: Sequence[float], period: int) -> float | None:
    if len(values) < period or period <= 0:
        return None
    return round(sum(values[-period:]) / period, 2)


def ema(values: Sequence[float], period: int) -> float | None:
    if len(values) < period or period <= 0:
        return None
    k = 2.0 / (period + 1.0)
    cur = sum(values[:period]) / period
    for v in values[period:]:
        cur = v * k + cur * (1.0 - k)
    return round(cur, 2)


def wilder_rsi(closes: Sequence[float], period: int = 14) -> float | None:
    if len(closes) < period + 1:
        return None
    deltas = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    gains = [max(0.0, d) for d in deltas]
    losses = [max(0.0, -d) for d in deltas]
    avg_g = sum(gains[:period]) / period
    avg_l = sum(losses[:period]) / period
    for i in range(period, len(deltas)):
        avg_g = (avg_g * (period - 1) + gains[i]) / period
        avg_l = (avg_l * (period - 1) + losses[i]) / period
    if avg_l == 0.0:
        return 100.0
    rs = avg_g / avg_l
    return round(100.0 - (100.0 / (1.0 + rs)), 1)


def wilder_atr(bars: Sequence[KlineBar], period: int = 14) -> float | None:
    if len(bars) < period + 1:
        return None
    trs: list[float] = []
    for i in range(1, len(bars)):
        hi, lo, prev_c = bars[i].high, bars[i].low, bars[i - 1].close
        trs.append(max(hi - lo, abs(hi - prev_c), abs(lo - prev_c)))
    atr = sum(trs[:period]) / period
    for tr in trs[period:]:
        atr = (atr * (period - 1) + tr) / period
    return round(atr, 2)


def wilder_adx(bars: Sequence[KlineBar], period: int = 14) -> float | None:
    if len(bars) < period * 2 + 1:
        return None
    trs: list[float] = []
    plus_dm: list[float] = []
    minus_dm: list[float] = []
    for i in range(1, len(bars)):
        cur, prev = bars[i], bars[i - 1]
        trs.append(max(cur.high - cur.low, abs(cur.high - prev.close), abs(cur.low - prev.close)))
        up_move = cur.high - prev.high
        dn_move = prev.low - cur.low
        plus_dm.append(up_move if (up_move > dn_move and up_move > 0) else 0.0)
        minus_dm.append(dn_move if (dn_move > up_move and dn_move > 0) else 0.0)
    sm_tr = sum(trs[:period])
    sm_p = sum(plus_dm[:period])
    sm_m = sum(minus_dm[:period])
    dx_list: list[float] = []
    for i in range(period, len(trs)):
        sm_tr = sm_tr - (sm_tr / period) + trs[i]
        sm_p = sm_p - (sm_p / period) + plus_dm[i]
        sm_m = sm_m - (sm_m / period) + minus_dm[i]
        if sm_tr <= 0:
            continue
        pdi = 100.0 * sm_p / sm_tr
        mdi = 100.0 * sm_m / sm_tr
        denom = pdi + mdi
        if denom > 0:
            dx_list.append(100.0 * abs(pdi - mdi) / denom)
    if len(dx_list) < period:
        return None
    adx = sum(dx_list[:period]) / period
    for dx in dx_list[period:]:
        adx = (adx * (period - 1) + dx) / period
    return round(adx, 1)


def realized_vol_30d(closes: Sequence[float]) -> tuple[float | None, float | None]:
    """Annualized 30D log-return volatility (%) and 1Y rolling percentile if enough bars."""
    if len(closes) < 31:
        return None, None
    log_rets = [math.log(closes[i] / closes[i - 1]) for i in range(1, len(closes)) if closes[i - 1] > 0 and closes[i] > 0]
    if len(log_rets) < 30:
        return None, None

    def _rv(window: Sequence[float]) -> float:
        mean = sum(window) / len(window)
        var = sum((x - mean) ** 2 for x in window) / max(1, len(window) - 1)
        return math.sqrt(var) * math.sqrt(365.0) * 100.0

    cur_rv = round(_rv(log_rets[-30:]), 1)
    if len(log_rets) < 394:
        return cur_rv, None
    hist = [_rv(log_rets[i - 30 : i]) for i in range(len(log_rets)-364, len(log_rets) + 1)]
    rank = sum(1 for x in hist if x <= hist[-1]) / len(hist) * 100.0
    return cur_rv, round(rank, 1)


def rolling_vwap(bars: Sequence[KlineBar], count: int) -> float | None:
    if len(bars) < count or count <= 0:
        return None
    sub = bars[-count:]
    vol_sum = sum(b.volume for b in sub)
    if vol_sum <= 0:
        return None
    pv = sum(((b.high + b.low + b.close) / 3.0) * b.volume for b in sub)
    return round(pv / vol_sum, 2)


MAX_PROFILE_BINS = 2048
MAX_PROFILE_ALLOCATIONS = 250_000


@dataclass(frozen=True, slots=True)
class Distribution:
    width: float
    target: float
    input_btc: float
    allocated_btc: float
    area_btc: float
    levels: dict[str, float] | None
    # Sparse allocation including slots touched only by zero-volume candles.
    bins: dict[int, float]

    def rows(self):
        return [[i*self.width, (i+1)*self.width, self.bins.get(i, 0.0),
                 self.bins.get(i, 0.0)/self.allocated_btc if self.allocated_btc else None,
                 "gap" if i not in self.bins else "zero" if not self.bins[i] else "allocated"]
                for i in range(min(self.bins), max(self.bins)+1)]


def distribution(bars: Sequence[KlineBar], bin_size: float = 100.0,
                 va_pct: float = 0.70) -> Distribution:
    """Validate the complete grid before allocating. Inputs must already be closed."""
    if not bars:
        raise ValueError("empty_window")
    if not math.isfinite(bin_size) or bin_size <= 0 or not 0 < va_pct <= 1:
        raise ValueError("invalid_profile_parameters")
    first, last, work = math.inf, -math.inf, 0
    for b in bars:
        if not (0 < b.low <= b.high <= 1e8 and math.isfinite(b.volume) and b.volume >= 0):
            raise ValueError("invalid_profile_input")
        if not math.isfinite(b.high / bin_size):
            raise ValueError("profile_grid_limit")
        low, high = math.floor(b.low / bin_size), math.floor(b.high / bin_size)
        first, last = min(first, low), max(last, high)
        work += high - low + 1
        if last - first + 1 > MAX_PROFILE_BINS or work > MAX_PROFILE_ALLOCATIONS:
            raise ValueError("profile_grid_limit")

    bins: dict[int, float] = {}
    for b in bars:
        low, high = math.floor(b.low / bin_size), math.floor(b.high / bin_size)
        per_bin = b.volume / (high - low + 1)
        if b.volume and not per_bin:
            raise ValueError("allocation_underflow")
        for i in range(low, high + 1):
            bins[i] = bins.get(i, 0.0) + per_bin
    ordered = sorted((i, v) for i, v in bins.items() if v > 0)
    source = sum(b.volume for b in bars)
    total = sum(v for _, v in ordered)
    if not math.isfinite(total) or not math.isfinite(source) or not math.isclose(
            source, total, rel_tol=1e-10, abs_tol=1e-12):
        raise ValueError("volume_conservation")
    if not ordered:
        return Distribution(bin_size, va_pct, source, total, 0.0, None, bins)
    poc_pos = max(range(len(ordered)), key=lambda i: ordered[i][1])
    target = total * va_pct
    lo_pos = hi_pos = poc_pos
    acc = ordered[poc_pos][1]
    while acc < target and (lo_pos > 0 or hi_pos < len(ordered) - 1):
        dn = ordered[lo_pos - 1][1] if lo_pos > 0 else -1.0
        up = ordered[hi_pos + 1][1] if hi_pos < len(ordered) - 1 else -1.0
        if up >= dn:
            hi_pos += 1
            acc += ordered[hi_pos][1]
        else:
            lo_pos -= 1
            acc += ordered[lo_pos][1]
    poc = round((ordered[poc_pos][0] + 0.5) * bin_size, 2)
    val = round(ordered[lo_pos][0] * bin_size, 2)
    vah = round((ordered[hi_pos][0] + 1.0) * bin_size, 2)
    if not 0 <= val <= poc <= vah <= 1e8 or not math.isfinite(acc):
        raise ValueError("volume_profile_ordering_violation")
    return Distribution(bin_size, va_pct, source, total, acc,
                        {"poc": poc, "val": val, "vah": vah}, bins)


def volume_profile(bars: Sequence[KlineBar], bin_size: float = 100.0,
                   va_pct: float = 0.70) -> dict[str, float] | None:
    """Compatibility view for S/R and historical snapshots."""
    try:
        return distribution(bars, bin_size, va_pct).levels
    except ValueError:
        return None


def pivots(bars: Sequence[KlineBar], side: str) -> list[int]:
    """Return confirmed centre indices, retaining ties as in legacy daily fractals."""
    extreme = max if side == "high" else min
    prices = [getattr(b, side) for b in bars]
    return [i for i in range(3, len(bars) - 3)
            if prices[i] == extreme(prices[i - 3:i + 4])]


def swing_levels_7bar(bars: Sequence[KlineBar], ref_price: float | None) -> dict[str, float | None]:
    """7-bar closed 1D fractal (L=3, R=3, last 120 bars)."""
    sub = bars[-120:]
    if len(sub) < 7:
        return {"upper": None, "lower": None, "floor": None}
    highs = [sub[i].high for i in pivots(sub, "high")]
    lows = [sub[i].low for i in pivots(sub, "low")]
    floor_px = round(min(lows), 2) if lows else round(min(b.low for b in sub), 2)
    if ref_price is None:
        return {
            "upper": round(highs[-1], 2) if highs else None,
            "lower": round(lows[-1], 2) if lows else None,
            "floor": floor_px,
        }
    above = [h for h in highs if h > ref_price]
    below = [l for l in lows if l < ref_price]
    return {
        "upper": round(above[-1], 2) if above else (round(max(highs), 2) if highs else None),
        "lower": round(below[-1], 2) if below else None,
        "floor": floor_px,
    }


def spot_cvd_btc(bars: Sequence[KlineBar], count: int) -> float | None:
    if len(bars) < count or count <= 0:
        return None
    sub = bars[-count:]
    return round(sum(2.0 * b.taker_buy_base - b.volume for b in sub), 2)


def absorption_proxies(bars_15m: Sequence[KlineBar], window: int = 8) -> dict[str, float | None]:
    """Derived 15m aggressor-volume vs close-location proxies + 4-bar sweep levels."""
    if len(bars_15m) < window:
        return {
            "delta_15m_btc": None,
            "delta_prev_15m_btc": None,
            "cvd_slope_15m": None,
            "chg_15m_pct": None,
            "demand_proxy": None,
            "supply_proxy": None,
            "sweep_low_4b_usd": None,
            "recent_high_4b_usd": None,
        }
    recent = bars_15m[-window:]
    last, prev = recent[-1], recent[-2]
    d1 = 2.0 * last.taker_buy_base - last.volume
    d0 = 2.0 * prev.taker_buy_base - prev.volume
    tot_v = sum(b.volume for b in recent)
    tot_d = sum(2.0 * b.taker_buy_base - b.volume for b in recent)
    slope = (tot_d / tot_v) if tot_v > 0 else None
    chg_pct = ((last.close - prev.close) / prev.close * 100.0) if prev.close > 0 else None

    dem = sup = dem_w = sup_w = 0.0
    for b in recent:
        span = b.high - b.low
        if span <= 0 or b.volume <= 0:
            continue
        sell_frac = max(0.0, (b.volume - b.taker_buy_base) / b.volume)
        buy_frac = max(0.0, b.taker_buy_base / b.volume)
        dem += sell_frac * ((b.close - b.low) / span)
        dem_w += sell_frac
        sup += buy_frac * ((b.high - b.close) / span)
        sup_w += buy_frac

    return {
        "delta_15m_btc": round(d1, 2),
        "delta_prev_15m_btc": round(d0, 2),
        "cvd_slope_15m": round(slope, 4) if slope is not None else None,
        "chg_15m_pct": round(chg_pct, 4) if chg_pct is not None else None,
        "demand_proxy": round(dem / dem_w, 4) if dem_w > 0 else None,
        "supply_proxy": round(sup / sup_w, 4) if sup_w > 0 else None,
        "sweep_low_4b_usd": round(min(b.low for b in recent[-4:]), 2),
        "recent_high_4b_usd": round(max(b.high for b in recent[-4:]), 2),
    }


def book_bands(bids, asks, mid=None):
    """Band coverage requires the outermost returned price to reach the edge."""
    from .timefmt import num_or_none

    def side(rows):
        prices = {}
        if not isinstance(rows, list):
            return {}
        for row in rows:
            if not isinstance(row, (list, tuple)) or len(row) < 2:
                return {}
            price, size = map(num_or_none, row[:2])
            if not price or price < 0 or size is None or size < 0 or prices.get(price, size) != size:
                return {}
            prices[price] = size
        return prices

    bid, ask = side(bids), side(asks)
    if bid and ask:
        mid = (max(bid)+min(ask))/2 if max(bid) < min(ask) else None
    out = {}
    for pct, label in ((0.005, "0.5"), (0.010, "1.0"), (0.020, "2.0")):
        if not mid or mid <= 0:
            out[label] = {}
            continue
        lo, hi = mid - mid*pct, mid + mid*pct
        b = sum(v for p,v in bid.items() if p >= lo) if bid and min(bid) <= lo else None
        a = sum(v for p,v in ask.items() if p <= hi) if ask and max(ask) >= hi else None
        imb = 100*(b-a)/(b+a) if b is not None and a is not None and b+a else None
        out[label] = dict(bid_btc=round(b,3) if b is not None else None,
                          ask_btc=round(a,3) if a is not None else None,
                          imb_pct=round(imb,2) if imb is not None else None,
                          coverage=[mid, lo, hi, min(bid,default=None), max(ask,default=None),
                                    b is not None, a is not None])
    return out


def publish_depth(put, venue, bands, ts, scope):
    for label, tag in (("0.5", "0_5pct"), ("1.0", "1pct"), ("2.0", "2pct")):
        values = bands.get(label) or {}
        for field, suffix, unit in (("coverage","coverage","rows"), ("bid_btc","bid","BTC"),
                                    ("ask_btc","ask","BTC"), ("imb_pct","imb","pct")):
            key = f"spot_flow.{venue}.l2_{suffix}_{tag}"
            if field != "coverage":
                key += "_" + unit.lower()
            put("spot_flow", key, values.get(field), unit, f"depth.band_{label}.{field}",
                "DERIVED", ts, "live_snapshot", scope=scope,
                missing_reason="unverified_depth" if not values else
                "incomplete_band_or_zero_denominator" if field == "imb_pct" else "side_depth_insufficient",
                notes=["Mid, lower, upper, lowest bid, highest ask (USDT), bid complete, ask complete."]
                if field == "coverage" else [f"See l2_coverage_{tag}."])

def contiguous(bars, step, end):
    """Longest contiguous suffix ending at the required exclusive boundary."""
    table = {b.open_ts: b for b in bars}
    rows = []
    while end-step in table:
        end -= step
        rows.append(table[end])
    return rows[::-1]


def percentile_rank(series: Sequence[float], current: float) -> float | None:
    if not series:
        return None
    cnt = sum(1 for x in series if x <= current)
    return round((cnt / len(series)) * 100.0, 1)


def pearson_corr(xs: Sequence[float], ys: Sequence[float]) -> float | None:
    n = min(len(xs), len(ys))
    if n < 10:
        return None
    x_s, y_s = xs[-n:], ys[-n:]
    mx = sum(x_s) / n
    my = sum(y_s) / n
    cov = sum((x - mx) * (y - my) for x, y in zip(x_s, y_s))
    vx = sum((x - mx) ** 2 for x in x_s)
    vy = sum((y - my) ** 2 for y in y_s)
    denom = math.sqrt(vx * vy)
    if denom <= 0:
        return None
    return round(cov / denom, 4)


def z_score_last(series: Sequence[float]) -> float | None:
    if len(series) < 20:
        return None
    mean = sum(series) / len(series)
    var = sum((x - mean) ** 2 for x in series) / max(1, len(series) - 1)
    sd = math.sqrt(var)
    if sd <= 0:
        return None
    return round((series[-1] - mean) / sd, 2)


def ema_series(values: Sequence[float], period: int) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    if len(values) < period or period <= 0:
        return out
    k = 2.0 / (period + 1.0)
    cur = sum(values[:period]) / period
    out[period - 1] = cur
    for i in range(period, len(values)):
        cur = values[i] * k + cur * (1.0 - k)
        out[i] = cur
    return out


def rsi_series(closes: Sequence[float], period: int = 14) -> list[float | None]:
    out: list[float | None] = [None] * len(closes)
    if len(closes) < period + 1 or period <= 0:
        return out
    gains = [max(0.0, closes[i] - closes[i - 1]) for i in range(1, len(closes))]
    losses = [max(0.0, closes[i - 1] - closes[i]) for i in range(1, len(closes))]
    avg_g = sum(gains[:period]) / period
    avg_l = sum(losses[:period]) / period
    out[period] = 100.0 if avg_l == 0.0 else 100.0 - (100.0 / (1.0 + avg_g / avg_l))
    for i in range(period, len(gains)):
        avg_g = (avg_g * (period - 1) + gains[i]) / period
        avg_l = (avg_l * (period - 1) + losses[i]) / period
        out[i + 1] = 100.0 if avg_l == 0.0 else 100.0 - (100.0 / (1.0 + avg_g / avg_l))
    return out


def macd(
    closes: Sequence[float], fast: int = 12, slow: int = 26, signal: int = 9
) -> tuple[float, float, float, list[float | None]] | None:
    """Return (macd_line, signal_line, histogram, hist_series) or None if insufficient warmup."""
    if len(closes) < slow + signal:
        return None
    ef = ema_series(closes, fast)
    es = ema_series(closes, slow)
    line: list[float | None] = [
        (ef[i] - es[i]) if (ef[i] is not None and es[i] is not None) else None for i in range(len(closes))
    ]
    valid_idx = [i for i, v in enumerate(line) if v is not None]
    if len(valid_idx) < signal:
        return None
    sig_valid = ema_series([float(line[i]) for i in valid_idx], signal)  # type: ignore[arg-type]
    sig_ser: list[float | None] = [None] * len(closes)
    hist_ser: list[float | None] = [None] * len(closes)
    for pos, idx in enumerate(valid_idx):
        sv = sig_valid[pos]
        if sv is not None and line[idx] is not None:
            sig_ser[idx] = sv
            hist_ser[idx] = float(line[idx]) - sv
    if sig_ser[-1] is None or line[-1] is None or hist_ser[-1] is None:
        return None
    return round(float(line[-1]), 2), round(float(sig_ser[-1]), 2), round(float(hist_ser[-1]), 2), hist_ser


def synthesize_weekly_bars(d1_bars: Sequence[KlineBar], now_ts: float | None = None) -> list[KlineBar]:
    """Build strictly complete Monday-00:00-UTC weekly bars from 7 consecutive closed daily bars."""
    offset = 4 * 86400  # 1970-01-01 was Thursday
    day_map = {
        b.open_ts: b
        for b in d1_bars
        if b.open_ts % 86400 == 0 and (now_ts is None or b.open_ts + 86400 <= int(now_ts))
    }
    if len(day_map) < 7:
        return []
    first_d, last_d = min(day_map), max(day_map)
    w_ts = first_d - ((first_d - offset) % 604800)
    if w_ts < first_d:
        w_ts += 604800
    out: list[KlineBar] = []
    while w_ts + 604800 <= last_d + 86400:
        if now_ts is not None and w_ts + 604800 > int(now_ts):
            break
        days = [day_map.get(w_ts + i * 86400) for i in range(7)]
        if all(d is not None for d in days):
            ds = [d for d in days if d is not None]
            out.append(
                KlineBar(
                    open_ts=w_ts,
                    close_ts=w_ts + 604800 - 1,
                    open=ds[0].open,
                    high=max(d.high for d in ds),
                    low=min(d.low for d in ds),
                    close=ds[-1].close,
                    volume=sum(d.volume for d in ds),
                    taker_buy_base=sum(d.taker_buy_base for d in ds),
                )
            )
        w_ts += 604800
    return out


def detect_divergences(
    bars: Sequence[KlineBar],
    osc_values: Sequence[float | None],
    step_sec: int,
    osc_name: str = "rsi14",
    left: int = 2,
    right: int = 2,
    max_bars_back: int = 120,
) -> list[list[Any]]:
    """Return neutral regular divergence rows [kind, osc, p1_ts, p2_ts, confirm_ts, p1, p2, o1, o2]."""
    if not bars or len(bars) != len(osc_values):
        return []
    start = max(0, len(bars) - max_bars_back)
    hi_pivs: list[tuple[int, float, float]] = []
    lo_pivs: list[tuple[int, float, float]] = []
    for i in range(max(start, left), len(bars) - right):
        ov = osc_values[i]
        if ov is None or not math.isfinite(ov):
            continue
        hi, lo = bars[i].high, bars[i].low
        others = [j for j in range(i - left, i + right + 1) if j != i]
        if all(hi >= bars[j].high for j in others) and any(hi > bars[j].high for j in others):
            hi_pivs.append((bars[i].open_ts, hi, float(ov)))
        if all(lo <= bars[j].low for j in others) and any(lo < bars[j].low for j in others):
            lo_pivs.append((bars[i].open_ts, lo, float(ov)))
    rows: list[list[Any]] = []
    for (t1, p1, o1), (t2, p2, o2) in zip(hi_pivs, hi_pivs[1:]):
        if p2 > p1 and o2 < o1:
            rows.append(["neg_regular", osc_name, t1, t2, t2 + (right + 1) * step_sec, round(p1, 2), round(p2, 2), round(o1, 2), round(o2, 2)])
    for (t1, p1, o1), (t2, p2, o2) in zip(lo_pivs, lo_pivs[1:]):
        if p2 < p1 and o2 > o1:
            rows.append(["pos_regular", osc_name, t1, t2, t2 + (right + 1) * step_sec, round(p1, 2), round(p2, 2), round(o1, 2), round(o2, 2)])
    rows.sort(key=lambda r: int(r[4]), reverse=True)
    return rows[:4]


def stored_window_drawdown(bars: Sequence[KlineBar]) -> list[Any] | None:
    """Return [bars_n, start_ts, peak_hi, peak_hi_ts, peak_close, trough, trough_ts, cur_close, dd_hi_pct, dd_cl_pct, recovered]."""
    if not bars:
        return None
    peak_i = max(range(len(bars)), key=lambda i: bars[i].high)
    peak_b = bars[peak_i]
    peak_close = max(b.close for b in bars)
    trough_b = min(bars[peak_i:], key=lambda b: b.low)
    cur = bars[-1].close
    dd_hi = round((cur / peak_b.high - 1.0) * 100.0, 2) if peak_b.high > 0 else None
    dd_cl = round((cur / peak_close - 1.0) * 100.0, 2) if peak_close > 0 else None
    return [
        len(bars), bars[0].open_ts, round(peak_b.high, 2), peak_b.open_ts,
        round(peak_close, 2), round(trough_b.low, 2), trough_b.open_ts,
        round(cur, 2), dd_hi, dd_cl, bool(cur >= peak_b.high),
    ]


def bs_25d_strikes(spot: float | None, atm_iv_pct: float | None, dte: float | None) -> tuple[float | None, float | None]:
    """Return (~25-delta put_strike, ~25-delta call_strike) using stdlib log-normal delta."""
    if not spot or not atm_iv_pct or not dte or spot <= 0 or atm_iv_pct <= 0 or dte <= 0:
        return None, None
    z = 0.67448975
    t_yr = float(dte) / 365.0
    sigma = float(atm_iv_pct) / 100.0
    sig_sqrt_t = sigma * math.sqrt(t_yr)
    drift = 0.5 * sigma * sigma * t_yr
    return float(spot) * math.exp(-z * sig_sqrt_t + drift), float(spot) * math.exp(z * sig_sqrt_t + drift)
