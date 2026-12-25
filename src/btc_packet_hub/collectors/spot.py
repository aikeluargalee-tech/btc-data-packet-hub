"""Direct spot & kline collectors: Binance Vision (15m/1h/4h/1d + L2) and Coinbase/Kraken."""

from __future__ import annotations

from typing import Any

from btc_packet_hub.envelope import count_statuses, make_metric, make_spoke_health
from btc_packet_hub.fetcher import combine_digests, fetch_json_with_meta
from btc_packet_hub.indicators import (
    KlineBar,
    absorption_proxies,
    book_bands, publish_depth, contiguous,
    detect_divergences,
    ema,
    macd,
    parse_binance_klines,
    realized_vol_30d,
    rolling_vwap,
    rsi_series,
    sma,
    spot_cvd_btc,
    stored_window_drawdown,
    swing_levels_7bar,
    synthesize_weekly_bars,
    wilder_adx,
    wilder_atr,
    wilder_rsi,
)
from btc_packet_hub import intraday
from btc_packet_hub.levels import publish
from btc_packet_hub.profiles import publish_profiles
from btc_packet_hub.profile_links import publish_links as publish_profile_links
from btc_packet_hub.interactions import publish_events
from btc_packet_hub.zones import publish_zones
from btc_packet_hub.timefmt import num_or_none, parse_iso_utc


def collect_binance_spot(
    now_ts: float,
    cfg: dict[str, Any],
    *,
    raw_override: dict[str, Any] | None = None,
    prior_bin_1m: list[list[Any]] | None = None,
    prior_eac_events: list[dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], dict[str, dict[str, dict[str, Any]]], dict[str, Any]]:
    src_cfg = cfg["sources"]["binance_spot"]
    max_age_h = float(cfg["spoke_max_age_h"]["binance_spot"])
    m_ages = cfg["metric_max_age_h"]
    skew_s = float(cfg.get("future_skew_s", 600.0))

    raw: dict[str, Any] = {}
    errors: list[str] = []
    digests: list[str | None] = []

    endpoints = {
        "ticker": "https://data-api.binance.vision/api/v3/ticker/price?symbol=BTCUSDT",
        "ticker_24hr": "https://data-api.binance.vision/api/v3/ticker/24hr?symbol=BTCUSDT",
        "k1m": "https://data-api.binance.vision/api/v3/klines?symbol=BTCUSDT&interval=1m&limit=1000",
        "k15m": "https://data-api.binance.vision/api/v3/klines?symbol=BTCUSDT&interval=15m&limit=100",
        "k1h": "https://data-api.binance.vision/api/v3/klines?symbol=BTCUSDT&interval=1h&limit=750",
        "k4h": "https://data-api.binance.vision/api/v3/klines?symbol=BTCUSDT&interval=4h&limit=120",
        "k1d": "https://data-api.binance.vision/api/v3/klines?symbol=BTCUSDT&interval=1d&limit=400",
        "depth": "https://data-api.binance.vision/api/v3/depth?symbol=BTCUSDT&limit=5000",
    }
    if raw_override is not None:
        raw = raw_override
    else:
        for k, url in endpoints.items():
            data, err, dig = fetch_json_with_meta(url)
            raw[k] = data
            if dig:
                digests.append(dig)
            if err:
                errors.append(f"{k}:{err}")

    sections: dict[str, dict[str, dict[str, Any]]] = {"structure": {}, "spot_flow": {}}
    live_px = num_or_none((raw.get("ticker") or {}).get("price") if isinstance(raw.get("ticker"), dict) else None)
    bad_tick = isinstance(raw.get("ticker"), dict) and raw["ticker"].get("price") is not None and (
        live_px is None or not 0.01 <= live_px <= 1e8)
    if bad_tick:
        live_px = None
    invalid_h, invalid_d, invalid_q = [], [], []
    hour = int(now_ts)//3600*3600
    if live_px is not None:
        live_px = round(live_px, 2)

    bars_15m = parse_binance_klines(raw.get("k15m"), now_ts, step=900, invalid=invalid_q)
    bars_1h = parse_binance_klines(raw.get("k1h"), now_ts, step=3600, invalid=invalid_h)
    bars_4h = parse_binance_klines(raw.get("k4h"), now_ts, step=14400)
    bars_1d = parse_binance_klines(raw.get("k1d"), now_ts, step=86400, invalid=invalid_d)

    def put(
        sec: str,
        key: str,
        val: Any,
        unit: str,
        up_path: str,
        epi: str,
        ts: float | None,
        cadence: str,
        *,
        scope: str = "binance_btcusdt",
        missing_reason: str | None = None,
        conflict_reason: str | None = None,
        notes: list[str] | None = None,
    ) -> None:
        sections[sec][key] = make_metric(
            value=val,
            unit=unit,
            source=f"binance_spot:{up_path}",
            epistemic_class=epi,
            as_of_ts=ts,
            now_ts=now_ts,
            max_age_h=float(m_ages[cadence]),
            future_skew_s=skew_s,
            scope=scope,
            cadence=cadence,
            missing_reason=missing_reason,
            conflict_reason=conflict_reason,
            notes=notes,
        )

    # --- 1D STRUCTURE ---
    d1_ts = float(bars_1d[-1].close_ts + 1) if bars_1d else None
    days = contiguous(bars_1d, 86400, hour//86400*86400)
    d1_closes = [b.close for b in days[-259:]]
    d1_last = bars_1d[-1] if bars_1d else None
    d1_sma50 = sma(d1_closes, 50)
    d1_sma200 = sma(d1_closes, 200)
    d1_ema21 = ema(d1_closes, 21)
    d1_atr14 = wilder_atr(bars_1d, 14)
    d1_adx14 = wilder_adx(bars_1d, 14)
    d1_rsi14 = wilder_rsi(d1_closes, 14)
    d1_rv30, d1_rv30_pctl = realized_vol_30d([b.close for b in days])
    put("structure", "structure.binance.rv_coverage", [len(days), min(365,max(0,len(days)-30))],
        "rows", "derived:klines(1d).coverage", "DERIVED", d1_ts, "closed_1d",
        notes=["Consecutive closes and available 30-return samples. Require 31 and 395 closes for RV and yearly rank."])
    d1_vol_sma9 = sma([b.volume for b in bars_1d], 9)
    st_scope = "binance_btcusdt_closed_utc"

    put("structure", "structure.binance.d1_close_usd", round(d1_last.close, 2) if d1_last else None, "USD", "klines(1d).close", "OBSERVED", d1_ts, "closed_1d", scope=st_scope)
    put("structure", "structure.binance.d1_sma50_usd", d1_sma50, "USD", "derived:klines(1d).sma50", "DERIVED", d1_ts, "closed_1d", scope=st_scope)
    put("structure", "structure.binance.d1_sma200_usd", d1_sma200, "USD", "derived:klines(1d).sma200", "DERIVED", d1_ts, "closed_1d", scope=st_scope)
    put("structure", "structure.binance.d1_ema21_usd", d1_ema21, "USD", "derived:klines(1d).ema21", "DERIVED", d1_ts, "closed_1d", scope=st_scope)
    put("structure", "structure.binance.d1_dist_sma200_pct", round((d1_last.close / d1_sma200 - 1.0) * 100.0, 2) if (d1_last and d1_sma200) else None, "pct", "derived:klines(1d).dist_sma200", "DERIVED", d1_ts, "closed_1d", scope=st_scope)
    put("structure", "structure.binance.d1_dist_ema21_pct", round((d1_last.close / d1_ema21 - 1.0) * 100.0, 2) if (d1_last and d1_ema21) else None, "pct", "derived:klines(1d).dist_ema21", "DERIVED", d1_ts, "closed_1d", scope=st_scope)
    put("structure", "structure.binance.d1_live_dist_sma200_pct", round((live_px / d1_sma200 - 1.0) * 100.0, 2) if (live_px and d1_sma200) else None, "pct", "derived:live_vs_sma200", "DERIVED", now_ts if live_px else d1_ts, "live_snapshot", scope=st_scope)
    put("structure", "structure.binance.d1_live_dist_ema21_pct", round((live_px / d1_ema21 - 1.0) * 100.0, 2) if (live_px and d1_ema21) else None, "pct", "derived:live_vs_ema21", "DERIVED", now_ts if live_px else d1_ts, "live_snapshot", scope=st_scope)
    put("structure", "structure.binance.d1_atr14_usd", d1_atr14, "USD", "derived:klines(1d).atr14", "DERIVED", d1_ts, "closed_1d", scope=st_scope)
    put("structure", "structure.binance.d1_atr14_pct", round((d1_atr14 / d1_last.close) * 100.0, 2) if (d1_atr14 and d1_last and d1_last.close) else None, "pct", "derived:klines(1d).atr14_pct", "DERIVED", d1_ts, "closed_1d", scope=st_scope)
    put("structure", "structure.binance.d1_adx14", d1_adx14, "index_0_100", "derived:klines(1d).adx14", "DERIVED", d1_ts, "closed_1d", scope=st_scope)
    put("structure", "structure.binance.d1_rsi14", d1_rsi14, "index_0_100", "derived:klines(1d).rsi14", "DERIVED", d1_ts, "closed_1d", scope=st_scope)
    put("structure", "structure.binance.d1_rv30_pct", d1_rv30, "pct", "derived:klines(1d).rv30", "DERIVED", d1_ts, "closed_1d", scope=st_scope)
    put("structure", "structure.binance.d1_rv30_1y_percentile", d1_rv30_pctl, "percentile_0_100", "derived:klines(1d).rv30_pctl", "DERIVED", d1_ts, "closed_1d", scope=st_scope)
    put("structure", "structure.binance.d1_volume_btc", round(d1_last.volume, 2) if d1_last else None, "BTC", "klines(1d).volume", "OBSERVED", d1_ts, "closed_1d", scope=st_scope)
    put("structure", "structure.binance.d1_volume_sma9_btc", d1_vol_sma9, "BTC", "derived:klines(1d).vol_sma9", "DERIVED", d1_ts, "closed_1d", scope=st_scope)
    put("structure", "structure.binance.d1_volume_vs_sma9_pct", round((d1_last.volume / d1_vol_sma9) * 100.0, 1) if (d1_last and d1_vol_sma9) else None, "pct", "derived:klines(1d).vol_vs_sma9", "DERIVED", d1_ts, "closed_1d", scope=st_scope)

    frac = swing_levels_7bar(bars_1d, live_px or (d1_last.close if d1_last else None))
    put("structure", "structure.binance.d1_fractal_upper_usd", frac["upper"], "USD", "derived:klines(1d).fractal_7bar_upper", "DERIVED", d1_ts, "closed_1d", scope=st_scope)
    put("structure", "structure.binance.d1_fractal_lower_usd", frac["lower"], "USD", "derived:klines(1d).fractal_7bar_lower", "DERIVED", d1_ts, "closed_1d", scope=st_scope)
    put("structure", "structure.binance.d1_fractal_floor_usd", frac["floor"], "USD", "derived:klines(1d).fractal_7bar_floor", "DERIVED", d1_ts, "closed_1d", scope=st_scope)

    # T1 (1D/1W MACD, 1W RSI14, regular divergences) & B5 (stored-window drawdown)
    d1_all_closes = [b.close for b in days]
    d1_macd_res = macd(d1_all_closes, 12, 26, 9)
    d1_rsi_ser = rsi_series(d1_all_closes, 14)
    d1_divs = detect_divergences(days, d1_rsi_ser, 86400, "rsi14")
    if d1_macd_res:
        d1_divs.extend(detect_divergences(days, d1_macd_res[3], 86400, "macd_hist"))
        d1_divs.sort(key=lambda r: int(r[4]), reverse=True)
        d1_divs = d1_divs[:4]
    put("structure", "structure.binance.d1_macd_line", d1_macd_res[0] if d1_macd_res else None, "USD", "derived:klines(1d).macd_12_26_9", "DERIVED", d1_ts, "closed_1d", scope=st_scope)
    put("structure", "structure.binance.d1_macd_signal", d1_macd_res[1] if d1_macd_res else None, "USD", "derived:klines(1d).macd_signal_9", "DERIVED", d1_ts, "closed_1d", scope=st_scope)
    put("structure", "structure.binance.d1_macd_hist", d1_macd_res[2] if d1_macd_res else None, "USD", "derived:klines(1d).macd_hist", "DERIVED", d1_ts, "closed_1d", scope=st_scope)
    put("structure", "structure.binance.d1_divergences", d1_divs if days else None, "rows", "derived:klines(1d).divergences", "DERIVED", d1_ts, "closed_1d", scope=st_scope,
        notes=["kind, osc, pivot_1_ts, pivot_2_ts, confirm_ts, price_1, price_2, osc_1, osc_2"])
    dd_row = stored_window_drawdown(days)
    put("structure", "structure.binance.d1_drawdown_window", dd_row, "rows", "derived:klines(1d).stored_window_drawdown", "DERIVED", d1_ts, "closed_1d", scope=st_scope,
        notes=["Stored 1D window only: bars_n, start_ts, peak_high, peak_high_ts, peak_close, trough, trough_ts, cur_close, dd_high_pct, dd_close_pct, recovered"])

    w1_bars = synthesize_weekly_bars(days, now_ts=now_ts)
    w1_ts = float(w1_bars[-1].close_ts + 1) if w1_bars else None
    w1_closes = [b.close for b in w1_bars]
    w1_rsi_ser = rsi_series(w1_closes, 14)
    w1_macd_res = macd(w1_closes, 12, 26, 9)
    w1_divs = detect_divergences(w1_bars, w1_rsi_ser, 604800, "rsi14", max_bars_back=60)
    if w1_macd_res:
        w1_divs.extend(detect_divergences(w1_bars, w1_macd_res[3], 604800, "macd_hist", max_bars_back=60))
        w1_divs.sort(key=lambda r: int(r[4]), reverse=True)
        w1_divs = w1_divs[:4]
    put("structure", "structure.binance.w1_bars_closed", len(w1_bars), "bars", "derived:klines(1d).monday_utc_weekly", "DERIVED", w1_ts, "weekly", scope=st_scope)
    put("structure", "structure.binance.w1_rsi14", round(w1_rsi_ser[-1], 1) if w1_rsi_ser and w1_rsi_ser[-1] is not None else None, "index_0_100", "derived:klines(1w).rsi14", "DERIVED", w1_ts, "weekly", scope=st_scope)
    put("structure", "structure.binance.w1_macd_line", w1_macd_res[0] if w1_macd_res else None, "USD", "derived:klines(1w).macd_12_26_9", "DERIVED", w1_ts, "weekly", scope=st_scope)
    put("structure", "structure.binance.w1_macd_signal", w1_macd_res[1] if w1_macd_res else None, "USD", "derived:klines(1w).macd_signal_9", "DERIVED", w1_ts, "weekly", scope=st_scope)
    put("structure", "structure.binance.w1_macd_hist", w1_macd_res[2] if w1_macd_res else None, "USD", "derived:klines(1w).macd_hist", "DERIVED", w1_ts, "weekly", scope=st_scope)
    put("structure", "structure.binance.w1_divergences", w1_divs if w1_bars else None, "rows", "derived:klines(1w).divergences", "DERIVED", w1_ts, "weekly", scope=st_scope,
        notes=["kind, osc, pivot_1_ts, pivot_2_ts, confirm_ts, price_1, price_2, osc_1, osc_2"])

    # --- 4H STRUCTURE ---
    h4_ts = float(bars_4h[-1].close_ts + 1) if bars_4h else None
    h4_last = bars_4h[-1] if bars_4h else None
    h4_closes = [b.close for b in bars_4h]
    put("structure", "structure.binance.h4_close_usd", round(h4_last.close, 2) if h4_last else None, "USD", "klines(4h).close", "OBSERVED", h4_ts, "closed_4h", scope=st_scope)
    put("structure", "structure.binance.h4_atr14_usd", wilder_atr(bars_4h, 14), "USD", "derived:klines(4h).atr14", "DERIVED", h4_ts, "closed_4h", scope=st_scope)
    put("structure", "structure.binance.h4_adx14", wilder_adx(bars_4h, 14), "index_0_100", "derived:klines(4h).adx14", "DERIVED", h4_ts, "closed_4h", scope=st_scope)
    put("structure", "structure.binance.h4_rsi14", wilder_rsi(h4_closes, 14), "index_0_100", "derived:klines(4h).rsi14", "DERIVED", h4_ts, "closed_4h", scope=st_scope)
    for n_bars, tag in ((20, "h4_range20"), (60, "h4_range60")):
        sub = bars_4h[-n_bars:] if len(bars_4h) >= n_bars else []
        lo = round(min(b.low for b in sub), 2) if sub else None
        hi = round(max(b.high for b in sub), 2) if sub else None
        ref = live_px or (h4_last.close if h4_last else None)
        pos = round(((ref - lo) / (hi - lo)) * 100.0, 1) if (ref is not None and lo is not None and hi is not None and hi > lo) else None
        put("structure", f"structure.binance.{tag}_low_usd", lo, "USD", f"klines(4h).{tag}_low", "OBSERVED", h4_ts, "closed_4h", scope=st_scope)
        put("structure", f"structure.binance.{tag}_high_usd", hi, "USD", f"klines(4h).{tag}_high", "OBSERVED", h4_ts, "closed_4h", scope=st_scope)
        put("structure", f"structure.binance.{tag}_live_pos_pct", pos, "pct", f"derived:klines(4h).{tag}_pos", "DERIVED", h4_ts, "closed_4h", scope=st_scope)

    # --- 1H STRUCTURE & VOLUME PROFILES (24h, 7d, 30d) ---
    h1_ts = float(bars_1h[-1].close_ts + 1) if bars_1h else None
    h1_last = bars_1h[-1] if bars_1h else None
    put("structure", "structure.binance.h1_close_usd", round(h1_last.close, 2) if h1_last else None, "USD", "klines(1h).close", "OBSERVED", h1_ts, "closed_1h", scope=st_scope)
    put("structure", "structure.binance.h1_atr14_usd", wilder_atr(bars_1h, 14), "USD", "derived:klines(1h).atr14", "DERIVED", h1_ts, "closed_1h", scope=st_scope)
    put("structure", "structure.binance.h1_rolling_vwap_7d_usd", rolling_vwap(contiguous(bars_1h,3600,hour), 168), "USD", "derived:klines(1h).vwap_168", "DERIVED", h1_ts, "closed_1h", scope=st_scope)
    put("structure", "structure.binance.h1_rolling_vwap_30d_usd", rolling_vwap(contiguous(bars_1h,3600,hour), 720), "USD", "derived:klines(1h).vwap_720", "DERIVED", h1_ts, "closed_1h", scope=st_scope)

    # Legacy candle extrema, including crossed fallback references.
    if len(bars_1h) >= 24 and live_px is not None:
        w72 = bars_1h[-72:]
        below_1h = [b.low for b in w72 if b.low < live_px]
        above_1h = [b.high for b in w72 if b.high > live_px]
        sup_1h = round(max(below_1h) if below_1h else min(b.low for b in w72), 2)
        res_1h = round(min(above_1h) if above_1h else max(b.high for b in w72), 2)
    else:
        sup_1h = res_1h = None
    put("structure", "structure.binance.h1_support_72b_usd", sup_1h, "USD", "derived:klines(1h).support_72b", "DERIVED", h1_ts, "closed_1h", scope=st_scope)
    put("structure", "structure.binance.h1_resistance_72b_usd", res_1h, "USD", "derived:klines(1h).resistance_72b", "DERIVED", h1_ts, "closed_1h", scope=st_scope)

    sections["structure"]["structure.binance.d1_fractal_floor_usd"]["notes"] = [
        "Legacy minimum confirmed pivot low or raw minimum, independent of spot"]
    publish(put, sections["structure"], bars_1h, invalid_h, "h1", live_px, bad_tick)
    publish(put, sections["structure"], bars_1d, invalid_d, "d1", live_px, bad_tick)
    publish_zones(put, raw, now_ts, live_px, bad_tick)
    publish_events(put, raw, now_ts)

    publish_profiles(put, raw.get("k1h"), now_ts, sections["structure"])
    publish_profile_links(put, sections["structure"], now_ts)

    # --- SPOT FLOW: Live price, F1 rolling 24H summary, MULTI-TIMEFRAME SPOT CVD, 15m proxies, L2 ---
    spot_ts = now_ts if live_px is not None else None
    put("spot_flow", "spot_flow.binance.spot_usd", live_px, "USD", "ticker/price.price", "OBSERVED", spot_ts, "live_snapshot", conflict_reason="invalid_spot" if bad_tick else None)

    t24 = raw.get("ticker_24hr") if isinstance(raw.get("ticker_24hr"), dict) else None
    if t24 and num_or_none(t24.get("highPrice")) is not None:
        t24_open_ms = num_or_none(t24.get("openTime"))
        t24_close_ms = num_or_none(t24.get("closeTime"))
        t24_row = [
            int(t24_open_ms // 1000) if t24_open_ms else None,
            int(t24_close_ms // 1000) if t24_close_ms else int(now_ts),
            num_or_none(t24.get("lowPrice")),
            num_or_none(t24.get("highPrice")),
            num_or_none(t24.get("lastPrice")),
            num_or_none(t24.get("priceChangePercent")),
            num_or_none(t24.get("volume")),
            num_or_none(t24.get("quoteVolume")),
            int(t24["count"]) if t24.get("count") is not None else None,
        ]
        put("spot_flow", "spot_flow.binance.rolling_24h_summary", t24_row, "rows", "ticker/24hr", "OBSERVED", now_ts, "live_snapshot",
            notes=["open_ts, close_ts, low_usdt, high_usdt, last_usdt, chg_pct, vol_btc, quote_vol_usdt, trade_count"])

    m15_ts = float(bars_15m[-1].close_ts + 1) if bars_15m else None
    for tag, step, count, end in (
        ("15m", 900, 1, int(now_ts)//900*900), ("1h", 900, 4, int(now_ts)//900*900),
        ("1h_aligned", 900, 4, hour), ("1h_1hbars", 3600, 1, hour),
        ("4h", 3600, 4, hour), ("24h", 3600, 24, hour),
        ("7d", 3600, 168, hour), ("30d", 3600, 720, hour)):
        bars, invalid = (bars_15m, invalid_q) if step == 900 else (bars_1h, invalid_h)
        rows = contiguous(bars, step, end)[-count:]
        bad = any(end-count*step <= t < end for t in invalid) or any(
            not 0 <= b.taker_buy_base <= b.volume for b in rows)
        put("spot_flow", f"spot_flow.binance.spot_cvd_{tag}_btc",
            spot_cvd_btc(rows,count) if not bad and len(rows)==count else None,
            "BTC", f"derived:BTCUSDT.klines({step}s).cvd_{count}bar", "DERIVED",
            end if rows else None, "closed_15m" if step==900 and tag!="1h_aligned" else "closed_1h",
            conflict_reason="invalid_or_conflicting_slot" if bad else None,
            missing_reason="incomplete_cvd_window", notes=[f"UTC [{end-count*step},{end}) {len(rows)}/{count}"])

    # D4: exact 24x1H closed-bar interval delta (deterministic, prev_close_to_close)
    h1_contig = contiguous(bars_1h, 3600, hour)
    if len(h1_contig) >= 25:
        w24 = h1_contig[-24:]
        prev24_c = h1_contig[-25].close
        ret24 = round((w24[-1].close / prev24_c - 1.0) * 100.0, 4) if prev24_c > 0 else None
        cvd24 = spot_cvd_btc(w24, 24)
        bad24 = any(hour - 24 * 3600 <= t < hour for t in invalid_h)
        put(
            "spot_flow",
            "spot_flow.binance.interval_delta_24h",
            [int(w24[0].open_ts), hour, 24, True, ret24, cvd24] if not bad24 else None,
            "rows",
            "derived:BTCUSDT.klines(1h).interval_delta_24h",
            "DERIVED",
            hour,
            "closed_1h",
            conflict_reason="invalid_or_conflicting_slot" if bad24 else None,
            notes=["start_ts, end_ts, bars_count, exact_24h_match, return_pct (prev_close_to_close), spot_cvd_btc"],
        )

    d1_net_taker = round(2.0 * d1_last.taker_buy_base - d1_last.volume, 2) if d1_last else None
    d1_tbr = round((d1_last.taker_buy_base / d1_last.volume) * 100.0, 2) if (d1_last and d1_last.volume > 0) else None
    put("spot_flow", "spot_flow.binance.last_1d_net_taker_btc", d1_net_taker, "BTC", "derived:klines(1d).net_taker", "DERIVED", d1_ts, "closed_1d")
    put("spot_flow", "spot_flow.binance.last_1d_taker_buy_ratio_pct", d1_tbr, "pct", "derived:klines(1d).taker_buy_ratio", "DERIVED", d1_ts, "closed_1d")

    ab = absorption_proxies(contiguous(bars_15m,900,int(now_ts)//900*900), window=8)
    put("spot_flow", "spot_flow.binance.spot_delta_15m_btc", ab["delta_15m_btc"], "BTC", "derived:klines(15m).delta_last", "DERIVED", m15_ts, "closed_15m")
    put("spot_flow", "spot_flow.binance.spot_delta_prev_15m_btc", ab["delta_prev_15m_btc"], "BTC", "derived:klines(15m).delta_prev", "DERIVED", m15_ts, "closed_15m")
    put("spot_flow", "spot_flow.binance.spot_cvd_slope_15m", ab["cvd_slope_15m"], "ratio", "derived:klines(15m).cvd_slope_8b", "DERIVED", m15_ts, "closed_15m")
    put("spot_flow", "spot_flow.binance.price_change_15m_pct", ab["chg_15m_pct"], "pct", "derived:klines(15m).chg_pct", "DERIVED", m15_ts, "closed_15m")
    put("spot_flow", "spot_flow.binance.demand_absorption_proxy", ab["demand_proxy"], "ratio", "proxy:klines(15m).demand_absorption", "ESTIMATED", m15_ts, "closed_15m", notes=["proxy_not_direct_orderflow"])
    put("spot_flow", "spot_flow.binance.supply_absorption_proxy", ab["supply_proxy"], "ratio", "proxy:klines(15m).supply_absorption", "ESTIMATED", m15_ts, "closed_15m", notes=["proxy_not_direct_orderflow"])
    put("spot_flow", "spot_flow.binance.sweep_low_15m_4b_usd", ab["sweep_low_4b_usd"], "USD", "klines(15m).sweep_low_4b", "OBSERVED", m15_ts, "closed_15m")
    put("spot_flow", "spot_flow.binance.recent_high_15m_4b_usd", ab["recent_high_4b_usd"], "USD", "klines(15m).recent_high_4b", "OBSERVED", m15_ts, "closed_15m")

    depth = raw.get("depth") if isinstance(raw.get("depth"), dict) else {}
    bands = book_bands(depth.get("bids"), depth.get("asks"))
    depth_ts = now_ts if depth.get("bids") else None
    publish_depth(put, "binance", bands, depth_ts, "binance_btcusdt")

    # Wave 2: Closed 1m -> 3m/5m/15m intraday engine, crash evidence, CCAM (6/24/144m), EAC (60m)
    merged_bin_1m: list[list[Any]] = []
    merged_eac_events: list[dict[str, Any]] = []
    if raw.get("k1m") is not None or prior_bin_1m or prior_eac_events:
        fresh_1m = intraday.parse_binance_1m(raw.get("k1m"), now_ts)
        merged_bin_1m = intraday.merge_1m_rows(prior_bin_1m, fresh_1m, now_ts, keep_hours=48)

        # F9: Automatic exact 1D CCAM backfill [day_close - 288*60, day_close) (144m baseline + 144m tail)
        day_close = (int(now_ts) // 86400) * 86400
        req_1d_start = day_close - 288 * 60
        present_1m = {int(r[0]) for r in merged_bin_1m}
        need_1d_backfill = any((req_1d_start + i * 60) not in present_1m for i in range(288))
        bf_raw = raw.get("k1m_backfill") if raw_override is not None else None
        if raw_override is None and need_1d_backfill:
            bf_url = (
                "https://data-api.binance.vision/api/v3/klines"
                f"?symbol=BTCUSDT&interval=1m&startTime={req_1d_start * 1000}&endTime={(day_close - 60) * 1000}&limit=500"
            )
            bf_data, bf_err, bf_dig = fetch_json_with_meta(bf_url)
            if bf_dig:
                digests.append(bf_dig)
            if bf_err:
                errors.append(f"k1m_backfill:{bf_err}")
            bf_raw = bf_data
        if bf_raw is not None:
            bf_rows = intraday.parse_binance_1m(bf_raw, now_ts)
            merged_bin_1m = intraday.merge_1m_rows(merged_bin_1m, bf_rows, now_ts, keep_hours=48)

        m1_ts = float(merged_bin_1m[-1][0] + 60) if merged_bin_1m else None
        put("spot_flow", "spot_flow.binance.bars_1m_stored", len(merged_bin_1m), "bars", "klines(1m).stored_48h", "OBSERVED", m1_ts or now_ts, "closed_1m", scope=st_scope)
        b3m, cov3 = intraday.aggregate_1m_bars(merged_bin_1m, 3, now_ts)
        b5m, cov5 = intraday.aggregate_1m_bars(merged_bin_1m, 5, now_ts)
        b15m, cov15 = intraday.aggregate_1m_bars(merged_bin_1m, 15, now_ts)
        bar_note = ["open_ts, close_ts, o, h, l, c, vol_btc, quote_vol, taker_buy_btc, taker_sell_btc, signed_delta_btc, trades, ret_pct, range_pct, prev_close, open_to_close_pct; return_basis: prev_close_to_close"]
        for tag, b_rows, step_s, cad, epi in (
            ("1m", merged_bin_1m, 60, "closed_1m", "OBSERVED"),
            ("3m", b3m, 180, "closed_3m", "DERIVED"),
            ("5m", b5m, 300, "closed_5m", "DERIVED"),
            ("15m", b15m, 900, "closed_15m", "DERIVED"),
        ):
            summary = intraday.latest_bar_row(b_rows, step_s, has_taker=True, has_trades=True)
            if summary is not None:
                put("spot_flow", f"spot_flow.binance.intraday_{tag}_bar", summary, "rows", f"derived:klines(1m).{tag}_bar", epi, float(summary[1]), cad, scope=st_scope, notes=bar_note)
        put("spot_flow", "spot_flow.binance.intraday_coverage", [cov3, cov5, cov15], "rows", "derived:klines(1m).coverage", "DERIVED", m1_ts or now_ts, "closed_1m", scope=st_scope,
            notes=["3m, 5m, 15m rows: status, step_sec, usable_buckets, dropped_partial, missing_minutes, conflicts, first_open_ts, last_close_ts, dropped_edge_partial, dropped_internal_gap"])
        crash_rows = []
        for tag, b_rows, step_s in (("1m", merged_bin_1m, 60), ("3m", b3m, 180), ("5m", b5m, 300), ("15m", b15m, 900)):
            cr = intraday.crash_evidence_row(b_rows, step_s, has_taker=True)
            if cr is not None:
                crash_rows.append([tag, *cr])
        if crash_rows:
            put("spot_flow", "spot_flow.binance.crash_evidence", crash_rows, "rows", "derived:klines(1m).crash_evidence", "DERIVED", m1_ts or now_ts, "closed_1m", scope=st_scope,
                notes=["tf, status, open_ts, close_ts, ret_pct, range_pct, atr14, atr14_chg_pct, rel_vol, taker_sell_share_pct, flags, prev_close, open_to_close_pct; return_basis: prev_close_to_close"])
        ccam_rows, flagged_evs = intraday.evaluate_ccam(merged_bin_1m, [("1h", 3600, 6), ("4h", 14400, 24), ("1d", 86400, 144)], now_ts)
        merged_eac_events = intraday.merge_eac_events(prior_eac_events, flagged_evs, now_ts, keep_hours=48)
        eac_row = intraday.evaluate_eac(merged_bin_1m, merged_eac_events, now_ts, horizon_min=60)
        put("spot_flow", "spot_flow.binance.ccam_summary", ccam_rows, "rows", "derived:klines(1m).ccam", "DERIVED", m1_ts or now_ts, "closed_1m", scope=st_scope,
            notes=["label, status, close_ts, tail_mins, covered_mins, missing_mins, tail_ret_pct, tail_vol_btc, tail_delta_btc, taker_sell_share_pct, rel_vol, anomalies"])
        put("spot_flow", "spot_flow.binance.eac_summary", eac_row, "rows", "derived:klines(1m).eac", "DERIVED", m1_ts or now_ts, "closed_1m", scope=st_scope,
            notes=["overall_status, observatory_only, horizon_min, event_rows[tf, anchor_close_ts, anchor_px, state, outcome, elapsed_m, covered_m, missing_m, post_ret_pct, post_cvd_btc, anomalies, window_start_ts, window_end_exclusive_ts]"])

    all_m: dict[str, dict[str, Any]] = {}
    for s in sections.values():
        all_m.update(s)
    counts = count_statuses(all_m)

    if live_px is None and not bars_1h and not bars_1d:
        status = "OFFLINE"
    elif errors:
        status = "DEGRADED"
    else:
        status = "OK"

    health = make_spoke_health(
        spoke_id="binance_spot",
        name=src_cfg["name"],
        enabled=True,
        required=bool(src_cfg.get("required", True)),
        status=status,
        fetch_error="; ".join(errors) if errors else None,
        urls=src_cfg["urls"],
        upstream_schema_version="binance_vision_v3",
        upstream_version_or_batch=d1_last.open_ts if d1_last else None,
        built_ts=now_ts if status != "OFFLINE" else None,
        now_ts=now_ts,
        max_age_h=max_age_h,
        upstream_complete=(status == "OK"),
        upstream_gaps=errors,
        payload_sha256=combine_digests(digests),
        metrics_counts=counts,
        reasons=errors,
    )
    context = {"invalid_h": invalid_h, "bars_1h": bars_1h, "bars_1d": bars_1d, "bars_1m_bin": merged_bin_1m, "eac_events": merged_eac_events, "live_px": live_px, "rv30_pct": d1_rv30}
    return health, sections, context


def collect_spot_venues(
    now_ts: float,
    cfg: dict[str, Any],
    binance_ctx: dict[str, Any],
    *,
    raw_override: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """Collect Coinbase BTC-USD (+ 24h rolling premium vs Binance 1H) and Kraken XBTUSD."""
    src_cfg = cfg["sources"]["spot_venues"]
    max_age_h = float(cfg["spoke_max_age_h"]["spot_venues"])
    m_ages = cfg["metric_max_age_h"]
    skew_s = float(cfg.get("future_skew_s", 600.0))

    raw: dict[str, Any] = {}
    errors: list[str] = []
    digests: list[str | None] = []
    endpoints = {
        "cb_ticker": "https://api.exchange.coinbase.com/products/BTC-USD/ticker",
        "cb_candles": "https://api.exchange.coinbase.com/products/BTC-USD/candles?granularity=3600",
        "kraken": "https://api.kraken.com/0/public/Ticker?pair=XBTUSD",
        "cb_usdt": "https://api.exchange.coinbase.com/products/USDT-USD/ticker",
        "kr_usdt": "https://api.kraken.com/0/public/Ticker?pair=USDTUSD",
    }
    if raw_override is not None:
        raw = raw_override
    else:
        for k, url in endpoints.items():
            data, err, dig = fetch_json_with_meta(url)
            raw[k] = data
            if dig:
                digests.append(dig)
            if err:
                errors.append(f"{k}:{err}")

    bucket: dict[str, dict[str, Any]] = {}

    def put(key: str, val: Any, unit: str, up_path: str, epi: str, ts: float | None, cadence: str, scope: str) -> None:
        bucket[key] = make_metric(
            value=val,
            unit=unit,
            source=f"spot_venues:{up_path}",
            epistemic_class=epi,
            as_of_ts=ts,
            now_ts=now_ts,
            max_age_h=float(m_ages[cadence]),
            future_skew_s=skew_s,
            scope=scope,
            cadence=cadence,
        )

    cb_t = raw.get("cb_ticker") if isinstance(raw.get("cb_ticker"), dict) else {}
    cb_px = num_or_none(cb_t.get("price"))
    cb_ts = parse_iso_utc(cb_t.get("time")) or (now_ts if cb_px is not None else None)
    put("spot_flow.coinbase.spot_usd", round(cb_px, 2) if cb_px else None, "USD", "coinbase/ticker.price", "OBSERVED", cb_ts, "live_snapshot", "coinbase_btcusd")

    kr_res = (raw.get("kraken") or {}).get("result") if isinstance(raw.get("kraken"), dict) else {}
    kr_pair = kr_res.get("XXBTZUSD") if isinstance(kr_res, dict) else {}
    kr_px = num_or_none((kr_pair.get("c") or [None])[0]) if isinstance(kr_pair, dict) else None
    kr_ts = now_ts if kr_px is not None else None
    put("spot_flow.kraken.spot_usd", round(kr_px, 2) if kr_px else None, "USD", "kraken/Ticker.XXBTZUSD.c[0]", "OBSERVED", kr_ts, "live_snapshot", "kraken_xbtusd")

    bin_px = binance_ctx.get("live_px")
    prem_usd = round(cb_px - bin_px, 2) if (cb_px and bin_px) else None
    prem_bps = round(((cb_px / bin_px) - 1.0) * 10000.0, 2) if (cb_px and bin_px and bin_px > 0) else None
    put("spot_flow.coinbase_vs_binance.premium_usd", prem_usd, "USD", "derived:cb_vs_binance", "DERIVED", cb_ts, "live_snapshot", "coinbase_vs_binance")
    put("spot_flow.coinbase_vs_binance.premium_bps", prem_bps, "bps", "derived:cb_vs_binance_bps", "DERIVED", cb_ts, "live_snapshot", "coinbase_vs_binance")

    # 24h rolling Coinbase premium from closed 1H candles aligned with Binance 1H closed bars.
    cb_candles = raw.get("cb_candles") if isinstance(raw.get("cb_candles"), list) else []
    bin_bars_1h: list[KlineBar] = binance_ctx.get("bars_1h") or []
    bin_by_open = {b.open_ts: b.close for b in bin_bars_1h}
    end = int(now_ts)//3600*3600
    prices, bad = {}, {t for t in binance_ctx.get("invalid_h", []) if end-86400 <= t < end}
    for row in cb_candles:
        if not isinstance(row, list) or len(row)<5:
            continue
        t, price = num_or_none(row[0]), num_or_none(row[4])
        if t is None or not end-86400 <= t < end or t%3600:
            continue
        if not price or price < 0 or prices.get(t,price) != price:
            bad.add(t)
        prices[t] = price
    samples = [(prices[t]/bin_by_open[t]-1)*10000 for t in range(end-86400,end,3600)
               if t in prices and t in bin_by_open and t not in bad]
    prem_24h_avg = round(sum(samples)/24,2) if len(samples)==24 else None
    h1_ts = max((t+3600 for t in prices if t in bin_by_open and t not in bad),default=None)
    put("spot_flow.coinbase_vs_binance.premium_24h_matched_hours", len(samples), "hours",
        "derived:cb_binance_matched", "DERIVED", h1_ts, "closed_1h", "coinbase_vs_binance")
    put("spot_flow.coinbase_vs_binance.premium_24h_avg_bps", prem_24h_avg, "bps", "derived:cb_1h_vs_binance_1h", "DERIVED", h1_ts, "closed_1h", "coinbase_vs_binance")

    premium = bucket["spot_flow.coinbase_vs_binance.premium_24h_avg_bps"]
    if bad:
        premium.update(status="CONFLICT", reason="invalid_or_conflicting_premium_slot")
    elif prem_24h_avg is None:
        premium.update(reason=f"matched_{len(samples)}_of_24_hours")

    # F11: USDT/USD peg stability canary (Coinbase + Kraken, >25 bps deviation warning)
    cb_u_px = num_or_none((raw.get("cb_usdt") or {}).get("price")) if isinstance(raw.get("cb_usdt"), dict) else None
    if cb_u_px is not None and not (0.5 <= cb_u_px <= 1.5):
        cb_u_px = None
    kr_u_res = (raw.get("kr_usdt") or {}).get("result") if isinstance(raw.get("kr_usdt"), dict) else {}
    kr_u_pair = next(iter(kr_u_res.values()), {}) if isinstance(kr_u_res, dict) else {}
    kr_u_px = num_or_none((kr_u_pair.get("c") or [None])[0]) if isinstance(kr_u_pair, dict) else None
    if kr_u_px is not None and not (0.5 <= kr_u_px <= 1.5):
        kr_u_px = None
    if cb_u_px is not None or kr_u_px is not None:
        put("spot_flow.coinbase.usdt_usd_price", round(cb_u_px, 6) if cb_u_px is not None else None, "USD", "coinbase/USDT-USD.price", "OBSERVED", now_ts if cb_u_px is not None else None, "live_snapshot", "coinbase_usdt_usd")
        put("spot_flow.coinbase.usdt_usd_dev_bps", round((cb_u_px - 1.0) * 10000.0, 2) if cb_u_px is not None else None, "bps", "derived:cb_usdt_minus_1", "DERIVED", now_ts if cb_u_px is not None else None, "live_snapshot", "coinbase_usdt_usd")
        put("spot_flow.kraken.usdt_usd_price", round(kr_u_px, 6) if kr_u_px is not None else None, "USD", "kraken/USDTUSD.c[0]", "OBSERVED", now_ts if kr_u_px is not None else None, "live_snapshot", "kraken_usdt_usd")
        put("spot_flow.kraken.usdt_usd_dev_bps", round((kr_u_px - 1.0) * 10000.0, 2) if kr_u_px is not None else None, "bps", "derived:kr_usdt_minus_1", "DERIVED", now_ts if kr_u_px is not None else None, "live_snapshot", "kraken_usdt_usd")
        peg_warn = any(abs(x - 1.0) > 0.0025 for x in (cb_u_px, kr_u_px) if x is not None)
        put("spot_flow.stable_peg.usdt_status", "DEPEG_WARNING" if peg_warn else "OK", "label_neutral", "derived:usdt_peg_25bps", "DERIVED", now_ts, "live_snapshot", "usdt_usd_peg")
    counts = count_statuses(bucket)
    if cb_px is None and kr_px is None:
        status = "OFFLINE"
    elif errors or cb_px is None or kr_px is None:
        status = "DEGRADED"
    else:
        status = "OK"

    health = make_spoke_health(
        spoke_id="spot_venues",
        name=src_cfg["name"],
        enabled=True,
        required=bool(src_cfg.get("required", False)),
        status=status,
        fetch_error="; ".join(errors) if errors else None,
        urls=src_cfg["urls"],
        upstream_schema_version="coinbase_kraken_public",
        built_ts=now_ts if status != "OFFLINE" else None,
        now_ts=now_ts,
        max_age_h=max_age_h,
        upstream_complete=(status == "OK"),
        upstream_gaps=errors,
        payload_sha256=combine_digests(digests),
        metrics_counts=counts,
        reasons=errors,
    )
    return health, bucket
