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


def parse_binance_klines(raw: Any, now_ts: float) -> list[KlineBar]:
    """Parse Binance Vision klines and strictly exclude forming bars (close_ts > now_ts)."""
    if not isinstance(raw, list):
        return []
    bars: list[KlineBar] = []
    for row in raw:
        if not isinstance(row, (list, tuple)) or len(row) < 10:
            continue
        open_s = int(int(row[0]) // 1000)
        close_s = int(int(row[6]) // 1000)
        if close_s > int(now_ts):
            continue
        bars.append(
            KlineBar(
                open_ts=open_s,
                close_ts=close_s,
                open=float(row[1]),
                high=float(row[2]),
                low=float(row[3]),
                close=float(row[4]),
                volume=float(row[5]),
                taker_buy_base=float(row[9]),
            )
        )
    bars.sort(key=lambda b: b.open_ts)
    return bars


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
    if len(log_rets) < 60:
        return cur_rv, None
    hist = [_rv(log_rets[i - 30 : i]) for i in range(30, len(log_rets) + 1)]
    rank = sum(1 for x in hist if x <= cur_rv) / len(hist) * 100.0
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


def volume_profile(bars: Sequence[KlineBar], bin_size: float = 100.0, va_pct: float = 0.70) -> dict[str, float] | None:
    if not bars:
        return None
    bins: dict[int, float] = {}
    for b in bars:
        if b.volume <= 0:
            continue
        lo_idx = int(math.floor(b.low / bin_size))
        hi_idx = int(math.floor(b.high / bin_size))
        span = max(1, hi_idx - lo_idx + 1)
        per_bin = b.volume / span
        for idx in range(lo_idx, hi_idx + 1):
            bins[idx] = bins.get(idx, 0.0) + per_bin
    if not bins:
        return None
    ordered = sorted(bins.items())
    poc_pos = max(range(len(ordered)), key=lambda i: ordered[i][1])
    total = sum(v for _, v in ordered)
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
    return {"poc": poc, "val": val, "vah": vah}


def swing_levels_7bar(bars: Sequence[KlineBar], ref_price: float | None) -> dict[str, float | None]:
    """7-bar closed 1D fractal (L=3, R=3, last 120 bars)."""
    sub = bars[-120:]
    if len(sub) < 7:
        return {"upper": None, "lower": None, "floor": None}
    highs: list[float] = []
    lows: list[float] = []
    for i in range(3, len(sub) - 3):
        win = sub[i - 3 : i + 4]
        if sub[i].high >= max(b.high for b in win):
            highs.append(sub[i].high)
        if sub[i].low <= min(b.low for b in win):
            lows.append(sub[i].low)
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


def book_bands(bids: Any, asks: Any, mid: float | None) -> dict[str, dict[str, float] | None]:
    if not isinstance(bids, list) or not isinstance(asks, list) or not bids or not asks or not mid or mid <= 0:
        return {"0.5": None, "1.0": None, "2.0": None}
    out: dict[str, dict[str, float] | None] = {}
    for pct, label in ((0.005, "0.5"), (0.010, "1.0"), (0.020, "2.0")):
        lo = mid * (1.0 - pct)
        hi = mid * (1.0 + pct)
        bid_btc = sum(float(row[1]) for row in bids if isinstance(row, (list, tuple)) and len(row) >= 2 and float(row[0]) >= lo)
        ask_btc = sum(float(row[1]) for row in asks if isinstance(row, (list, tuple)) and len(row) >= 2 and float(row[0]) <= hi)
        denom = bid_btc + ask_btc
        imb = round(((bid_btc - ask_btc) / denom) * 100.0, 2) if denom > 0 else 0.0
        out[label] = {"bid_btc": round(bid_btc, 3), "ask_btc": round(ask_btc, 3), "imb_pct": imb}
    return out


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
