"""Direct spot & kline collectors: Binance Vision (15m/1h/4h/1d + L2) and Coinbase/Kraken."""

from __future__ import annotations

from typing import Any

from btc_packet_hub.envelope import count_statuses, make_metric, make_spoke_health
from btc_packet_hub.fetcher import combine_digests, fetch_json_with_meta
from btc_packet_hub.indicators import (
    KlineBar,
    absorption_proxies,
    book_bands,
    ema,
    parse_binance_klines,
    realized_vol_30d,
    rolling_vwap,
    sma,
    spot_cvd_btc,
    swing_levels_7bar,
    wilder_adx,
    wilder_atr,
    wilder_rsi,
)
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
        "k15m": "https://data-api.binance.vision/api/v3/klines?symbol=BTCUSDT&interval=15m&limit=100",
        "k1h": "https://data-api.binance.vision/api/v3/klines?symbol=BTCUSDT&interval=1h&limit=750",
        "k4h": "https://data-api.binance.vision/api/v3/klines?symbol=BTCUSDT&interval=4h&limit=120",
        "k1d": "https://data-api.binance.vision/api/v3/klines?symbol=BTCUSDT&interval=1d&limit=260",
        "depth": "https://data-api.binance.vision/api/v3/depth?symbol=BTCUSDT&limit=100",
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
    invalid_h, invalid_d = [], []
    if live_px is not None:
        live_px = round(live_px, 2)

    bars_15m = parse_binance_klines(raw.get("k15m"), now_ts)
    bars_1h = parse_binance_klines(raw.get("k1h"), now_ts, invalid=invalid_h)
    bars_4h = parse_binance_klines(raw.get("k4h"), now_ts)
    bars_1d = parse_binance_klines(raw.get("k1d"), now_ts, invalid=invalid_d)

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
    d1_ts = float(bars_1d[-1].open_ts) if bars_1d else None
    d1_closes = [b.close for b in bars_1d]
    d1_last = bars_1d[-1] if bars_1d else None
    d1_sma50 = sma(d1_closes, 50)
    d1_sma200 = sma(d1_closes, 200)
    d1_ema21 = ema(d1_closes, 21)
    d1_atr14 = wilder_atr(bars_1d, 14)
    d1_adx14 = wilder_adx(bars_1d, 14)
    d1_rsi14 = wilder_rsi(d1_closes, 14)
    d1_rv30, d1_rv30_pctl = realized_vol_30d(d1_closes)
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

    # --- 4H STRUCTURE ---
    h4_ts = float(bars_4h[-1].open_ts) if bars_4h else None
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
    h1_ts = float(bars_1h[-1].open_ts) if bars_1h else None
    h1_last = bars_1h[-1] if bars_1h else None
    put("structure", "structure.binance.h1_close_usd", round(h1_last.close, 2) if h1_last else None, "USD", "klines(1h).close", "OBSERVED", h1_ts, "closed_1h", scope=st_scope)
    put("structure", "structure.binance.h1_atr14_usd", wilder_atr(bars_1h, 14), "USD", "derived:klines(1h).atr14", "DERIVED", h1_ts, "closed_1h", scope=st_scope)
    put("structure", "structure.binance.h1_rolling_vwap_7d_usd", rolling_vwap(bars_1h, 168), "USD", "derived:klines(1h).vwap_168", "DERIVED", h1_ts, "closed_1h", scope=st_scope)
    put("structure", "structure.binance.h1_rolling_vwap_30d_usd", rolling_vwap(bars_1h, 720), "USD", "derived:klines(1h).vwap_720", "DERIVED", h1_ts, "closed_1h", scope=st_scope)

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

    # --- SPOT FLOW: Live price, MULTI-TIMEFRAME SPOT CVD (15m/1h/4h/24h/7d/30d), 15m proxies, L2 ---
    spot_ts = now_ts if live_px is not None else None
    put("spot_flow", "spot_flow.binance.spot_usd", live_px, "USD", "ticker/price.price", "OBSERVED", spot_ts, "live_snapshot", conflict_reason="invalid_spot" if bad_tick else None)

    m15_ts = float(bars_15m[-1].open_ts) if bars_15m else None
    put("spot_flow", "spot_flow.binance.spot_cvd_15m_btc", spot_cvd_btc(bars_15m, 1), "BTC", "derived:klines(15m).cvd_1bar", "DERIVED", m15_ts, "closed_15m")
    put("spot_flow", "spot_flow.binance.spot_cvd_1h_btc", spot_cvd_btc(bars_15m, 4), "BTC", "derived:klines(15m).cvd_4bar", "DERIVED", m15_ts, "closed_15m")
    put("spot_flow", "spot_flow.binance.spot_cvd_1h_1hbars_btc", spot_cvd_btc(bars_1h, 1), "BTC", "derived:klines(1h).cvd_1bar", "DERIVED", h1_ts, "closed_1h")
    put("spot_flow", "spot_flow.binance.spot_cvd_4h_btc", spot_cvd_btc(bars_1h, 4), "BTC", "derived:klines(1h).cvd_4bar", "DERIVED", h1_ts, "closed_1h")
    put("spot_flow", "spot_flow.binance.spot_cvd_24h_btc", spot_cvd_btc(bars_1h, 24), "BTC", "derived:klines(1h).cvd_24bar", "DERIVED", h1_ts, "closed_1h")
    put("spot_flow", "spot_flow.binance.spot_cvd_7d_btc", spot_cvd_btc(bars_1h, 168), "BTC", "derived:klines(1h).cvd_168bar", "DERIVED", h1_ts, "closed_1h")
    put("spot_flow", "spot_flow.binance.spot_cvd_30d_btc", spot_cvd_btc(bars_1h, 720), "BTC", "derived:klines(1h).cvd_720bar", "DERIVED", h1_ts, "closed_1h")

    d1_net_taker = round(2.0 * d1_last.taker_buy_base - d1_last.volume, 2) if d1_last else None
    d1_tbr = round((d1_last.taker_buy_base / d1_last.volume) * 100.0, 2) if (d1_last and d1_last.volume > 0) else None
    put("spot_flow", "spot_flow.binance.last_1d_net_taker_btc", d1_net_taker, "BTC", "derived:klines(1d).net_taker", "DERIVED", d1_ts, "closed_1d")
    put("spot_flow", "spot_flow.binance.last_1d_taker_buy_ratio_pct", d1_tbr, "pct", "derived:klines(1d).taker_buy_ratio", "DERIVED", d1_ts, "closed_1d")

    ab = absorption_proxies(bars_15m, window=8)
    put("spot_flow", "spot_flow.binance.spot_delta_15m_btc", ab["delta_15m_btc"], "BTC", "derived:klines(15m).delta_last", "DERIVED", m15_ts, "closed_15m")
    put("spot_flow", "spot_flow.binance.spot_delta_prev_15m_btc", ab["delta_prev_15m_btc"], "BTC", "derived:klines(15m).delta_prev", "DERIVED", m15_ts, "closed_15m")
    put("spot_flow", "spot_flow.binance.spot_cvd_slope_15m", ab["cvd_slope_15m"], "ratio", "derived:klines(15m).cvd_slope_8b", "DERIVED", m15_ts, "closed_15m")
    put("spot_flow", "spot_flow.binance.price_change_15m_pct", ab["chg_15m_pct"], "pct", "derived:klines(15m).chg_pct", "DERIVED", m15_ts, "closed_15m")
    put("spot_flow", "spot_flow.binance.demand_absorption_proxy", ab["demand_proxy"], "ratio", "proxy:klines(15m).demand_absorption", "ESTIMATED", m15_ts, "closed_15m", notes=["proxy_not_direct_orderflow"])
    put("spot_flow", "spot_flow.binance.supply_absorption_proxy", ab["supply_proxy"], "ratio", "proxy:klines(15m).supply_absorption", "ESTIMATED", m15_ts, "closed_15m", notes=["proxy_not_direct_orderflow"])
    put("spot_flow", "spot_flow.binance.sweep_low_15m_4b_usd", ab["sweep_low_4b_usd"], "USD", "klines(15m).sweep_low_4b", "OBSERVED", m15_ts, "closed_15m")
    put("spot_flow", "spot_flow.binance.recent_high_15m_4b_usd", ab["recent_high_4b_usd"], "USD", "klines(15m).recent_high_4b", "OBSERVED", m15_ts, "closed_15m")

    depth = raw.get("depth") if isinstance(raw.get("depth"), dict) else {}
    mid_px = live_px
    if depth.get("bids") and depth.get("asks"):
        mid_px = (float(depth["bids"][0][0]) + float(depth["asks"][0][0])) / 2.0
    bands = book_bands(depth.get("bids"), depth.get("asks"), mid_px)
    depth_ts = now_ts if depth.get("bids") else None
    for bkey, btag in (("0.5", "0_5pct"), ("1.0", "1pct"), ("2.0", "2pct")):
        b = bands.get(bkey) or {}
        put("spot_flow", f"spot_flow.binance.l2_bid_{btag}_btc", b.get("bid_btc"), "BTC", f"depth.band_{bkey}.bid_btc", "OBSERVED", depth_ts, "live_snapshot")
        put("spot_flow", f"spot_flow.binance.l2_ask_{btag}_btc", b.get("ask_btc"), "BTC", f"depth.band_{bkey}.ask_btc", "OBSERVED", depth_ts, "live_snapshot")
        put("spot_flow", f"spot_flow.binance.l2_imb_{btag}_pct", b.get("imb_pct"), "pct", f"depth.band_{bkey}.imb_pct", "DERIVED", depth_ts, "live_snapshot")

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
    context = {"bars_1h": bars_1h, "bars_1d": bars_1d, "live_px": live_px, "rv30_pct": d1_rv30}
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
    prem_24h_samples: list[float] = []
    for row in cb_candles:
        if isinstance(row, list) and len(row) >= 5:
            ots = int(row[0])
            if ots + 3600 <= int(now_ts) and ots in bin_by_open and bin_by_open[ots] > 0:
                prem_24h_samples.append(((float(row[4]) / bin_by_open[ots]) - 1.0) * 10000.0)
    prem_24h_avg = round(sum(prem_24h_samples[:24]) / len(prem_24h_samples[:24]), 2) if len(prem_24h_samples) >= 6 else None
    h1_ts = float(bin_bars_1h[-1].open_ts) if bin_bars_1h else None
    put("spot_flow.coinbase_vs_binance.premium_24h_avg_bps", prem_24h_avg, "bps", "derived:cb_1h_vs_binance_1h", "DERIVED", h1_ts, "closed_1h", "coinbase_vs_binance")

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
