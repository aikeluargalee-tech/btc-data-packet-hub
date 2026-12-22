"""Adapter for P02 (BTC-AI-Navigator metrics.json). Pure read-only normalization."""

from __future__ import annotations

from typing import Any

from btc_packet_hub.envelope import (
    count_statuses,
    get_nested,
    make_metric,
    make_spoke_health,
    str_list,
    str_or_none,
)
from btc_packet_hub.timefmt import epoch_seconds, is_finite_number, num_or_none, parse_iso_utc


def normalize_p02(
    payload: dict[str, Any] | None,
    fetch_error: str | None,
    now_ts: float,
    cfg: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, dict[str, dict[str, Any]]]]:
    src_cfg = cfg["sources"]["p02"]
    max_age_h = float(cfg["spoke_max_age_h"]["p02"])
    m_ages = cfg["metric_max_age_h"]
    skew_s = float(cfg.get("future_skew_s", 600.0))

    sections: dict[str, dict[str, dict[str, Any]]] = {
        "structure": {},
        "spot_flow": {},
        "derivs": {},
        "onchain": {},
        "flows": {},
        "macro": {},
        "network": {},
    }

    offline_reason = f"spoke_offline:{fetch_error or 'metrics_json_unavailable'}"
    built_ts = epoch_seconds(payload.get("built_ts")) if isinstance(payload, dict) else None
    spoke_stale = False
    reasons: list[str] = []
    secondary: list[str] = []

    if payload is None:
        reasons.append(fetch_error or "metrics.json unavailable")
    else:
        if built_ts is None:
            spoke_stale = True
            reasons.append("missing_built_ts")
        elif built_ts > now_ts + skew_s:
            spoke_stale = True
            reasons.append("built_ts_in_future")
        elif (now_ts - built_ts) / 3600.0 > max_age_h:
            spoke_stale = True
            reasons.append(f"built_age_{(now_ts - built_ts) / 3600.0:.2f}h_exceeds_{max_age_h:.1f}h")

    gaps = str_list(payload.get("gaps")) if isinstance(payload, dict) else []
    complete = payload.get("complete") if isinstance(payload, dict) and isinstance(payload.get("complete"), bool) else None
    bad_sections: list[str] = []
    if isinstance(payload, dict):
        for sec in payload.get("sections") or []:
            if isinstance(sec, dict):
                st = (str_or_none(sec.get("status")) or "UNKNOWN").upper()
                if st != "OK":
                    bad_sections.append(f"{str_or_none(sec.get('id')) or 'unknown'}:{st}")
        if complete is False:
            reasons.append("upstream_complete_false")
        elif complete is None:
            reasons.append("upstream_complete_missing")
        if gaps:
            reasons.append(f"upstream_gaps:{','.join(gaps)}")
        if bad_sections:
            reasons.append(f"upstream_sections_not_ok:{','.join(bad_sections)}")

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
        scope: str | None = None,
        inherit_spoke_stale: bool = False,
        conflict_reason: str | None = None,
        notes: list[str] | None = None,
        verbatim: bool = False,
    ) -> None:
        m_max = float(m_ages[cadence])
        mr = offline_reason if payload is None else None
        sections[sec][key] = make_metric(
            value=val,
            unit=unit,
            source=f"p02:{up_path}",
            epistemic_class=epi,
            as_of_ts=ts,
            now_ts=now_ts,
            max_age_h=m_max,
            future_skew_s=skew_s,
            scope=scope,
            cadence=cadence,
            spoke_stale=(spoke_stale and inherit_spoke_stale and payload is not None),
            missing_reason=mr,
            conflict_reason=conflict_reason,
            notes=notes,
            verbatim_upstream_text=verbatim,
        )

    p = payload if isinstance(payload, dict) else {}

    # --- 1. STRUCTURE (closed UTC klines on Binance BTCUSDT) ---
    st = p.get("structure") if isinstance(p.get("structure"), dict) else {}
    d1 = st.get("d1") if isinstance(st.get("d1"), dict) else {}
    h4 = st.get("h4") if isinstance(st.get("h4"), dict) else {}
    h1 = st.get("h1") if isinstance(st.get("h1"), dict) else {}
    d1_ts = epoch_seconds(d1.get("ts"))
    h4_ts = epoch_seconds(h4.get("ts"))
    h1_ts = epoch_seconds(h1.get("ts"))
    st_scope = "binance_btcusdt_closed_utc"

    for fld, unit, epi in (
        ("close", "USD", "OBSERVED"),
        ("sma50", "USD", "DERIVED"),
        ("sma200", "USD", "DERIVED"),
        ("ema21", "USD", "DERIVED"),
        ("dist_sma200_pct", "pct", "DERIVED"),
        ("dist_ema21_pct", "pct", "DERIVED"),
        ("live_dist_sma200_pct", "pct", "DERIVED"),
        ("live_dist_ema21_pct", "pct", "DERIVED"),
        ("atr14", "USD", "DERIVED"),
        ("atr14_pct", "pct", "DERIVED"),
        ("adx14", "index_0_100", "DERIVED"),
        ("rsi14", "index_0_100", "DERIVED"),
        ("rv30_pct", "pct", "DERIVED"),
        ("rv30_1y_percentile", "percentile_0_100", "DERIVED"),
        ("volume_btc", "BTC", "OBSERVED"),
        ("volume_sma9_btc", "BTC", "DERIVED"),
        ("volume_vs_sma9_pct", "pct", "DERIVED"),
    ):
        suffix = f"d1_{fld}_usd" if (unit == "USD" and not fld.endswith("_usd")) else f"d1_{fld}"
        put("structure", f"structure.nav.{suffix}", num_or_none(d1.get(fld)), unit, f"structure.d1.{fld}", epi, d1_ts, "closed_1d", scope=st_scope)

    sl7 = d1.get("swing_levels_7bar") if isinstance(d1.get("swing_levels_7bar"), dict) else {}
    lower_st = str_or_none(sl7.get("lower_level_status"))
    put("structure", "structure.nav.d1_fractal_upper_usd", num_or_none(get_nested(sl7, "upper_level", "price")), "USD", "structure.d1.swing_levels_7bar.upper_level.price", "DERIVED", d1_ts, "closed_1d", scope=st_scope)
    put("structure", "structure.nav.d1_fractal_lower_usd", num_or_none(get_nested(sl7, "lower_level", "price")), "USD", "structure.d1.swing_levels_7bar.lower_level.price", "DERIVED", d1_ts, "closed_1d", scope=st_scope, notes=([f"lower_level_status:{lower_st}"] if lower_st else None))
    put("structure", "structure.nav.d1_fractal_floor_usd", num_or_none(get_nested(sl7, "structural_floor", "price")), "USD", "structure.d1.swing_levels_7bar.structural_floor.price", "DERIVED", d1_ts, "closed_1d", scope=st_scope)

    for fld, unit, epi in (
        ("close", "USD", "OBSERVED"),
        ("atr14", "USD", "DERIVED"),
        ("adx14", "index_0_100", "DERIVED"),
        ("rsi14", "index_0_100", "DERIVED"),
    ):
        suffix = f"h4_{fld}_usd" if unit == "USD" else f"h4_{fld}"
        put("structure", f"structure.nav.{suffix}", num_or_none(h4.get(fld)), unit, f"structure.h4.{fld}", epi, h4_ts, "closed_4h", scope=st_scope)

    for rname in ("range_20", "range_60"):
        tag = rname.replace("_", "")
        r = h4.get(rname) if isinstance(h4.get(rname), dict) else {}
        put("structure", f"structure.nav.h4_{tag}_low_usd", num_or_none(r.get("low")), "USD", f"structure.h4.{rname}.low", "OBSERVED", h4_ts, "closed_4h", scope=st_scope)
        put("structure", f"structure.nav.h4_{tag}_high_usd", num_or_none(r.get("high")), "USD", f"structure.h4.{rname}.high", "OBSERVED", h4_ts, "closed_4h", scope=st_scope)
        put("structure", f"structure.nav.h4_{tag}_live_pos_pct", num_or_none(r.get("live_pos_pct")), "pct", f"structure.h4.{rname}.live_pos_pct", "DERIVED", h4_ts, "closed_4h", scope=st_scope)

    put("structure", "structure.nav.h1_close_usd", num_or_none(h1.get("close")), "USD", "structure.h1.close", "OBSERVED", h1_ts, "closed_1h", scope=st_scope)
    put("structure", "structure.nav.h1_atr14_usd", num_or_none(h1.get("atr14")), "USD", "structure.h1.atr14", "DERIVED", h1_ts, "closed_1h", scope=st_scope)
    put("structure", "structure.nav.h1_rolling_vwap_7d_usd", num_or_none(h1.get("rolling_vwap_7d")), "USD", "structure.h1.rolling_vwap_7d", "DERIVED", h1_ts, "closed_1h", scope=st_scope)
    put("structure", "structure.nav.h1_rolling_vwap_30d_usd", num_or_none(h1.get("rolling_vwap_30d")), "USD", "structure.h1.rolling_vwap_30d", "DERIVED", h1_ts, "closed_1h", scope=st_scope)
    put("structure", "structure.nav.h1_avwap_swing_high_usd", num_or_none(get_nested(h1, "anchored_vwap_swing_high", "vwap")), "USD", "structure.h1.anchored_vwap_swing_high.vwap", "DERIVED", h1_ts, "closed_1h", scope=st_scope)
    put("structure", "structure.nav.h1_avwap_swing_low_usd", num_or_none(get_nested(h1, "anchored_vwap_swing_low", "vwap")), "USD", "structure.h1.anchored_vwap_swing_low.vwap", "DERIVED", h1_ts, "closed_1h", scope=st_scope)

    for vp_key, vp_tag in (("volume_profile", "vp30d"), ("volume_profile_7d", "vp7d")):
        vp = st.get(vp_key) if isinstance(st.get(vp_key), dict) else {}
        poc = num_or_none(vp.get("poc"))
        vah = num_or_none(vp.get("vah"))
        val = num_or_none(vp.get("val"))
        vp_conflict = None
        if poc is not None and vah is not None and val is not None and not (val <= poc <= vah):
            vp_conflict = "volume_profile_ordering_violation"
        vp_notes = [f"method:{vp['method']}"] if isinstance(vp.get("method"), str) else None
        put("structure", f"structure.nav.{vp_tag}_poc_usd", poc, "USD", f"structure.{vp_key}.poc", "DERIVED", h1_ts, "closed_1h", scope=st_scope, conflict_reason=vp_conflict, notes=vp_notes)
        put("structure", f"structure.nav.{vp_tag}_vah_usd", vah, "USD", f"structure.{vp_key}.vah", "DERIVED", h1_ts, "closed_1h", scope=st_scope, conflict_reason=vp_conflict, notes=vp_notes)
        put("structure", f"structure.nav.{vp_tag}_val_usd", val, "USD", f"structure.{vp_key}.val", "DERIVED", h1_ts, "closed_1h", scope=st_scope, conflict_reason=vp_conflict, notes=vp_notes)

    # --- 2. SPOT FLOW ---
    sf = p.get("spot_flow") if isinstance(p.get("spot_flow"), dict) else {}
    sf_ts = epoch_seconds(sf.get("ts"))
    venues = sf.get("venues") if isinstance(sf.get("venues"), dict) else {}
    for vname, vscope in (("binance", "binance_btcusdt"), ("coinbase", "coinbase_btcusd"), ("kraken", "kraken_btcusd"), ("okx", "okx_btcusdt")):
        put("spot_flow", f"spot_flow.nav.spot_{vname}_usd", num_or_none(venues.get(vname)), "USD", f"spot_flow.venues.{vname}", "OBSERVED", sf_ts, "live_snapshot", scope=vscope, inherit_spoke_stale=True)

    put("spot_flow", "spot_flow.nav.live_spot_ref_usd", num_or_none(sf.get("live_spot_ref")), "USD", "spot_flow.live_spot_ref", "OBSERVED", sf_ts, "live_snapshot", scope="binance_btcusdt", inherit_spoke_stale=True)
    put("spot_flow", "spot_flow.nav.venue_spread_pct", num_or_none(sf.get("venue_spread_pct")), "pct", "spot_flow.venue_spread_pct", "DERIVED", sf_ts, "live_snapshot", scope="multi_venue_spot", inherit_spoke_stale=True)
    put("spot_flow", "spot_flow.nav.venues_agree", sf.get("venues_agree") if isinstance(sf.get("venues_agree"), bool) else None, "flag", "spot_flow.venues_agree", "DERIVED", sf_ts, "live_snapshot", scope="multi_venue_spot", inherit_spoke_stale=True)
    put("spot_flow", "spot_flow.nav.coinbase_premium_usd", num_or_none(sf.get("coinbase_premium_usd")), "USD", "spot_flow.coinbase_premium_usd", "DERIVED", sf_ts, "live_snapshot", scope="coinbase_vs_binance", inherit_spoke_stale=True)
    put("spot_flow", "spot_flow.nav.coinbase_premium_bps", num_or_none(sf.get("coinbase_premium_bps")), "bps", "spot_flow.coinbase_premium_bps", "DERIVED", sf_ts, "live_snapshot", scope="coinbase_vs_binance", inherit_spoke_stale=True)
    put("spot_flow", "spot_flow.nav.coinbase_premium_24h_avg_bps", num_or_none(sf.get("coinbase_premium_24h_avg_bps")), "bps", "spot_flow.coinbase_premium_24h_avg_bps", "DERIVED", sf_ts, "live_snapshot", scope="coinbase_vs_binance", inherit_spoke_stale=True)
    put("spot_flow", "spot_flow.nav.coinbase_premium_7d_avg_bps", num_or_none(sf.get("coinbase_premium_7d_avg_bps")), "bps", "spot_flow.coinbase_premium_7d_avg_bps", "DERIVED", sf_ts, "live_snapshot", scope="coinbase_vs_binance", inherit_spoke_stale=True)

    cvd = sf.get("spot_cvd_btc") if isinstance(sf.get("spot_cvd_btc"), dict) else {}
    cvd_scope = f"{str_or_none(sf.get('spot_cvd_venue')) or 'binance'}_spot"
    for win in ("24h", "7d", "30d"):
        put("spot_flow", f"spot_flow.nav.spot_cvd_{win}_btc", num_or_none(cvd.get(win)), "BTC", f"spot_flow.spot_cvd_btc.{win}", "DERIVED", sf_ts, "live_snapshot", scope=cvd_scope, inherit_spoke_stale=True)
    put("spot_flow", "spot_flow.nav.last_1d_taker_buy_ratio_pct", num_or_none(sf.get("last_1d_taker_buy_ratio_pct")), "pct", "spot_flow.last_1d_taker_buy_ratio_pct", "DERIVED", d1_ts or sf_ts, "closed_1d", scope=cvd_scope)
    put("spot_flow", "spot_flow.nav.last_1d_net_taker_btc", num_or_none(sf.get("last_1d_net_taker_btc")), "BTC", "spot_flow.last_1d_net_taker_btc", "DERIVED", d1_ts or sf_ts, "closed_1d", scope=cvd_scope)

    l2 = sf.get("l2_order_book") if isinstance(sf.get("l2_order_book"), dict) else {}
    bands = l2.get("bands") if isinstance(l2.get("bands"), dict) else {}
    l2_scope = "l2_multi_venue_visible_book"
    for bkey, btag in (("0.5", "0_5pct"), ("1.0", "1pct"), ("2.0", "2pct")):
        b = bands.get(bkey) if isinstance(bands.get(bkey), dict) else {}
        put("spot_flow", f"spot_flow.nav.l2_bid_{btag}_btc", num_or_none(b.get("bid_btc")), "BTC", f"spot_flow.l2_order_book.bands.{bkey}.bid_btc", "OBSERVED", sf_ts, "live_snapshot", scope=l2_scope, inherit_spoke_stale=True)
        put("spot_flow", f"spot_flow.nav.l2_ask_{btag}_btc", num_or_none(b.get("ask_btc")), "BTC", f"spot_flow.l2_order_book.bands.{bkey}.ask_btc", "OBSERVED", sf_ts, "live_snapshot", scope=l2_scope, inherit_spoke_stale=True)
        put("spot_flow", f"spot_flow.nav.l2_imb_{btag}_pct", num_or_none(b.get("imb_pct")), "pct", f"spot_flow.l2_order_book.bands.{bkey}.imb_pct", "DERIVED", sf_ts, "live_snapshot", scope=l2_scope, inherit_spoke_stale=True)
    for side in ("bid", "ask"):
        wall = l2.get(f"top_{side}_wall") if isinstance(l2.get(f"top_{side}_wall"), dict) else {}
        wnote = [f"venue:{wall['venue']}"] if isinstance(wall.get("venue"), str) else None
        put("spot_flow", f"spot_flow.nav.l2_top_{side}_wall_usd", num_or_none(wall.get("price")), "USD", f"spot_flow.l2_order_book.top_{side}_wall.price", "OBSERVED", sf_ts, "live_snapshot", scope=l2_scope, inherit_spoke_stale=True, notes=wnote)
        put("spot_flow", f"spot_flow.nav.l2_top_{side}_wall_btc", num_or_none(wall.get("btc")), "BTC", f"spot_flow.l2_order_book.top_{side}_wall.btc", "OBSERVED", sf_ts, "live_snapshot", scope=l2_scope, inherit_spoke_stale=True, notes=wnote)

    # --- 3. DERIVS (venue-separated + CMC all_crypto + P02 CoinGlass global) ---
    dv = p.get("derivs") if isinstance(p.get("derivs"), dict) else {}
    dv_ts = epoch_seconds(dv.get("ts"))
    fr = dv.get("funding_8h_pct") if isinstance(dv.get("funding_8h_pct"), dict) else {}
    oi = dv.get("open_interest") if isinstance(dv.get("open_interest"), dict) else {}
    basis = dv.get("basis_pct") if isinstance(dv.get("basis_pct"), dict) else {}
    pcvd = dv.get("perp_cvd_btc") if isinstance(dv.get("perp_cvd_btc"), dict) else {}
    tt = dv.get("okx_top_trader") if isinstance(dv.get("okx_top_trader"), dict) else {}

    put("derivs", "derivs.nav.funding_8h_okx_pct", num_or_none(fr.get("okx")), "pct", "derivs.funding_8h_pct.okx", "OBSERVED", dv_ts, "live_snapshot", scope="okx_btc_usdt_swap", inherit_spoke_stale=True)
    put("derivs", "derivs.nav.funding_8h_deribit_pct", num_or_none(fr.get("deribit")), "pct", "derivs.funding_8h_pct.deribit", "OBSERVED", dv_ts, "live_snapshot", scope="deribit_btc_perp", inherit_spoke_stale=True)
    put("derivs", "derivs.nav.funding_okx_pctl_90d", num_or_none(dv.get("okx_funding_percentile_90d")), "percentile_0_100", "derivs.okx_funding_percentile_90d", "DERIVED", dv_ts, "live_snapshot", scope="okx_btc_usdt_swap", inherit_spoke_stale=True)
    put("derivs", "derivs.nav.oi_okx_btc", num_or_none(oi.get("okx_btc")), "BTC", "derivs.open_interest.okx_btc", "OBSERVED", dv_ts, "live_snapshot", scope="okx_btc_usdt_swap", inherit_spoke_stale=True)
    put("derivs", "derivs.nav.oi_okx_usd", num_or_none(oi.get("okx_usd")), "USD", "derivs.open_interest.okx_usd", "OBSERVED", dv_ts, "live_snapshot", scope="okx_btc_usdt_swap", inherit_spoke_stale=True)
    put("derivs", "derivs.nav.oi_okx_4h_delta_btc", num_or_none(oi.get("okx_4h_delta_btc")), "BTC", "derivs.open_interest.okx_4h_delta_btc", "DERIVED", dv_ts, "closed_4h", scope="okx_btc_usdt_swap")
    put("derivs", "derivs.nav.oi_okx_4h_delta_pct", num_or_none(oi.get("okx_4h_delta_pct")), "pct", "derivs.open_interest.okx_4h_delta_pct", "DERIVED", dv_ts, "closed_4h", scope="okx_btc_usdt_swap")
    put("derivs", "derivs.nav.oi_okx_24h_delta_btc", num_or_none(oi.get("okx_24h_delta_btc")), "BTC", "derivs.open_interest.okx_24h_delta_btc", "DERIVED", dv_ts, "closed_4h", scope="okx_btc_usdt_swap")
    put("derivs", "derivs.nav.oi_okx_24h_delta_pct", num_or_none(oi.get("okx_24h_delta_pct")), "pct", "derivs.open_interest.okx_24h_delta_pct", "DERIVED", dv_ts, "closed_4h", scope="okx_btc_usdt_swap")
    put("derivs", "derivs.nav.oi_deribit_btc", num_or_none(oi.get("deribit_btc")), "BTC", "derivs.open_interest.deribit_btc", "OBSERVED", dv_ts, "live_snapshot", scope="deribit_btc_perp", inherit_spoke_stale=True)
    put("derivs", "derivs.nav.oi_deribit_usd", num_or_none(oi.get("deribit_usd")), "USD", "derivs.open_interest.deribit_usd", "OBSERVED", dv_ts, "live_snapshot", scope="deribit_btc_perp", inherit_spoke_stale=True)
    put("derivs", "derivs.nav.basis_okx_pct", num_or_none(basis.get("okx")), "pct", "derivs.basis_pct.okx", "DERIVED", dv_ts, "live_snapshot", scope="okx_btc_usdt_swap", inherit_spoke_stale=True)
    put("derivs", "derivs.nav.basis_deribit_pct", num_or_none(basis.get("deribit")), "pct", "derivs.basis_pct.deribit", "DERIVED", dv_ts, "live_snapshot", scope="deribit_btc_perp", inherit_spoke_stale=True)
    put("derivs", "derivs.nav.okx_perp_price_usd", num_or_none(dv.get("okx_perp_price")), "USD", "derivs.okx_perp_price", "OBSERVED", dv_ts, "live_snapshot", scope="okx_btc_usdt_swap", inherit_spoke_stale=True)
    put("derivs", "derivs.nav.perp_cvd_7d_btc", num_or_none(pcvd.get("7d")), "BTC", "derivs.perp_cvd_btc.7d", "DERIVED", dv_ts, "closed_1d", scope="okx_btc_usdt_swap")
    put("derivs", "derivs.nav.perp_cvd_30d_btc", num_or_none(pcvd.get("30d")), "BTC", "derivs.perp_cvd_btc.30d", "DERIVED", dv_ts, "closed_1d", scope="okx_btc_usdt_swap")
    put("derivs", "derivs.nav.okx_top_trader_ls_ratio", num_or_none(tt.get("ls_ratio")), "ratio", "derivs.okx_top_trader.ls_ratio", "OBSERVED", dv_ts, "live_snapshot", scope="okx_top_trader", inherit_spoke_stale=True)
    put("derivs", "derivs.nav.okx_top_trader_long_pct", num_or_none(tt.get("long_pct")), "pct", "derivs.okx_top_trader.long_pct", "OBSERVED", dv_ts, "live_snapshot", scope="okx_top_trader", inherit_spoke_stale=True)

    # Deribit options
    opt = dv.get("options") if isinstance(dv.get("options"), dict) else {}
    opt_scope = "deribit_btc_options"
    put("derivs", "derivs.nav.opt_dvol", num_or_none(opt.get("dvol")), "vol_pts", "derivs.options.dvol", "OBSERVED", dv_ts, "live_snapshot", scope=opt_scope, inherit_spoke_stale=True)
    put("derivs", "derivs.nav.opt_dvol_pctl", num_or_none(opt.get("dvol_percentile")), "percentile_0_100", "derivs.options.dvol_percentile", "DERIVED", dv_ts, "live_snapshot", scope=opt_scope, inherit_spoke_stale=True)
    put("derivs", "derivs.nav.opt_iv_rv_spread_vol_pts", num_or_none(opt.get("iv_rv_spread_vol_pts")), "vol_pts", "derivs.options.iv_rv_spread_vol_pts", "DERIVED", dv_ts, "live_snapshot", scope=opt_scope, inherit_spoke_stale=True)
    put("derivs", "derivs.nav.opt_atm_iv", num_or_none(opt.get("atm_iv")), "vol_pts", "derivs.options.atm_iv", "OBSERVED", dv_ts, "live_snapshot", scope=opt_scope, inherit_spoke_stale=True)
    put("derivs", "derivs.nav.opt_wing_skew", num_or_none(opt.get("wing_skew")), "vol_pts", "derivs.options.wing_skew", "ESTIMATED", dv_ts, "live_snapshot", scope=opt_scope, inherit_spoke_stale=True, notes=["method:approx_25d_bs"])
    put("derivs", "derivs.nav.opt_skew_put_strike_usd", num_or_none(opt.get("skew_put_strike")), "USD", "derivs.options.skew_put_strike", "ESTIMATED", dv_ts, "live_snapshot", scope=opt_scope, inherit_spoke_stale=True)
    put("derivs", "derivs.nav.opt_skew_put_iv", num_or_none(opt.get("skew_put_iv")), "vol_pts", "derivs.options.skew_put_iv", "OBSERVED", dv_ts, "live_snapshot", scope=opt_scope, inherit_spoke_stale=True)
    put("derivs", "derivs.nav.opt_skew_call_strike_usd", num_or_none(opt.get("skew_call_strike")), "USD", "derivs.options.skew_call_strike", "ESTIMATED", dv_ts, "live_snapshot", scope=opt_scope, inherit_spoke_stale=True)
    put("derivs", "derivs.nav.opt_skew_call_iv", num_or_none(opt.get("skew_call_iv")), "vol_pts", "derivs.options.skew_call_iv", "OBSERVED", dv_ts, "live_snapshot", scope=opt_scope, inherit_spoke_stale=True)
    put("derivs", "derivs.nav.opt_total_oi_contracts", num_or_none(opt.get("total_oi_contracts")), "contracts", "derivs.options.total_oi_contracts", "OBSERVED", dv_ts, "live_snapshot", scope=opt_scope, inherit_spoke_stale=True)
    put("derivs", "derivs.nav.opt_put_call_oi_ratio", num_or_none(opt.get("put_call_oi_ratio")), "ratio", "derivs.options.put_call_oi_ratio", "DERIVED", dv_ts, "live_snapshot", scope=opt_scope, inherit_spoke_stale=True)
    put("derivs", "derivs.nav.opt_max_pain_usd", num_or_none(opt.get("max_pain_usd")), "USD", "derivs.options.max_pain_usd", "DERIVED", dv_ts, "live_snapshot", scope=opt_scope, inherit_spoke_stale=True)
    put("derivs", "derivs.nav.opt_target_expiry", str_or_none(opt.get("target_expiry")), "label_neutral", "derivs.options.target_expiry", "OBSERVED", dv_ts, "live_snapshot", scope=opt_scope, inherit_spoke_stale=True)
    put("derivs", "derivs.nav.opt_target_dte_days", num_or_none(opt.get("dte")), "days", "derivs.options.dte", "DERIVED", dv_ts, "live_snapshot", scope=opt_scope, inherit_spoke_stale=True)
    larg = opt.get("largest_expiry") if isinstance(opt.get("largest_expiry"), dict) else {}
    put("derivs", "derivs.nav.opt_largest_expiry", str_or_none(larg.get("expiry")), "label_neutral", "derivs.options.largest_expiry.expiry", "OBSERVED", dv_ts, "live_snapshot", scope=opt_scope, inherit_spoke_stale=True)
    put("derivs", "derivs.nav.opt_largest_expiry_oi_contracts", num_or_none(larg.get("oi_contracts")), "contracts", "derivs.options.largest_expiry.oi_contracts", "OBSERVED", dv_ts, "live_snapshot", scope=opt_scope, inherit_spoke_stale=True)

    # CMC (explicit all_crypto scope — never compared to BTC-only!)
    cmc_fr_scope = str_or_none(fr.get("cmc_avg_scope")) or "all_crypto_mcap_gte_50m"
    put("derivs", "derivs.nav.cmc_funding_8h_avg_pct", num_or_none(fr.get("cmc_avg")), "pct", "derivs.funding_8h_pct.cmc_avg", "OBSERVED", dv_ts, "live_snapshot", scope=cmc_fr_scope, inherit_spoke_stale=True, notes=["non_btc_only_scope"])
    cmc_liq = dv.get("liquidations_estimated_cmc") if isinstance(dv.get("liquidations_estimated_cmc"), dict) else {}
    cmc_liq_scope = str_or_none(cmc_liq.get("scope")) or "all_crypto"
    for fld, key_name, unit in (
        ("total_24h_usd", "cmc_liq_total_24h_usd", "USD"),
        ("longs_24h_usd", "cmc_liq_longs_24h_usd", "USD"),
        ("shorts_24h_usd", "cmc_liq_shorts_24h_usd", "USD"),
        ("change_24h_pct", "cmc_liq_change_24h_pct", "pct"),
        ("shorts_cluster_24h", "cmc_liq_shorts_cluster_24h_usd", "USD"),
        ("longs_cluster_24h", "cmc_liq_longs_cluster_24h_usd", "USD"),
        ("magnet_7d", "cmc_liq_magnet_7d_usd", "USD"),
        ("above_share_pct", "cmc_liq_above_share_pct", "pct"),
    ):
        put("derivs", f"derivs.nav.{key_name}", num_or_none(cmc_liq.get(fld)), unit, f"derivs.liquidations_estimated_cmc.{fld}", "ESTIMATED", dv_ts, "live_snapshot", scope=cmc_liq_scope, inherit_spoke_stale=True, notes=["estimated_not_visible_l2", "non_btc_only_scope"])

    # P02's own CoinGlass global BTC read (distinct namespace: derivs.nav_cg.*)
    cg = dv.get("coinglass_btc_global") if isinstance(dv.get("coinglass_btc_global"), dict) else {}
    cg_ts = epoch_seconds(cg.get("ts"))
    cg_scope = str_or_none(cg.get("scope")) or "btc_all_venues"
    for fld, key_name, unit, epi in (
        ("global_oi_usd", "oi_usd", "USD", "OBSERVED"),
        ("global_oi_24h_pct", "oi_24h_pct", "pct", "OBSERVED"),
        ("oi_mcap_pctl", "oi_mcap_percentile", "percentile_0_100", "DERIVED"),
        ("btc_funding_8h_pct", "funding_8h_pct", "pct", "OBSERVED"),
        ("btc_funding_ann_pct", "funding_ann_pct", "pct", "DERIVED"),
        ("btc_liq_total_24h_usd", "liq_total_24h_usd", "USD", "ESTIMATED"),
        ("btc_liq_longs_24h_usd", "liq_longs_24h_usd", "USD", "ESTIMATED"),
        ("btc_liq_shorts_24h_usd", "liq_shorts_24h_usd", "USD", "ESTIMATED"),
        ("btc_liq_short_share_pct", "liq_short_share_pct", "pct", "DERIVED"),
        ("fut_spot_vol_ratio", "fut_spot_vol_ratio", "ratio", "DERIVED"),
        ("global_spot_net_24h_usd", "spot_net_24h_usd", "USD", "OBSERVED"),
        ("global_fut_net_24h_usd", "fut_net_24h_usd", "USD", "OBSERVED"),
        ("global_taker_buy_pct", "taker_buy_pct", "pct", "OBSERVED"),
    ):
        put("derivs", f"derivs.nav_cg.{key_name}", num_or_none(cg.get(fld)), unit, f"derivs.coinglass_btc_global.{fld}", epi, cg_ts, "hourly", scope=cg_scope)

    # --- 4. ON-CHAIN (per-ledger timestamps!) ---
    oc = p.get("onchain") if isinstance(p.get("onchain"), dict) else {}
    cm_ts = epoch_seconds(oc.get("coinmetrics_ts") or oc.get("ts"))
    cm_price_ts = epoch_seconds(oc.get("price_ts") or cm_ts)
    cm_mvrv_ts = epoch_seconds(oc.get("mvrv_ts") or cm_ts)
    cm_rp_ts = epoch_seconds(oc.get("realised_price_ts") or cm_ts)
    alg_ts = epoch_seconds(oc.get("algoros_ts") or oc.get("sopr_ts"))
    sopr_ts = epoch_seconds(oc.get("sopr_ts") or alg_ts)
    kote_ts = epoch_seconds(oc.get("kote_daily_ts"))
    ex_net_ts = epoch_seconds(oc.get("exchange_netflow_ts") or kote_ts)
    sip_ts = epoch_seconds(oc.get("supply_in_profit_ts") or kote_ts)

    for key_name, fld, unit, epi, ts in (
        ("price_usd", "price_usd", "USD", "OBSERVED", cm_price_ts),
        ("price_30d_pct", "price_30d_pct", "pct", "DERIVED", cm_price_ts),
        ("mvrv", "mvrv", "ratio", "OBSERVED", cm_mvrv_ts),
        ("mvrv_30d_pct", "mvrv_30d_pct", "pct", "DERIVED", cm_mvrv_ts),
        ("realised_price_derived_usd", "realised_price_derived_usd", "USD", "DERIVED", cm_rp_ts),
        ("price_to_realised_ratio", "price_to_realised_ratio", "ratio", "DERIVED", cm_rp_ts),
        ("live_spot_to_realised_ratio", "live_spot_to_realised_ratio", "ratio", "DERIVED", sf_ts or cm_rp_ts),
        ("live_spot_vs_realised_pct", "live_spot_vs_realised_pct", "pct", "DERIVED", sf_ts or cm_rp_ts),
        ("active_addresses", "active_addresses", "count", "OBSERVED", cm_ts),
        ("active_addresses_30d_pct", "active_addresses_30d_pct", "pct", "DERIVED", cm_ts),
        ("miner_issuance_usd", "miner_issuance_usd", "USD", "OBSERVED", cm_ts),
        ("miner_issuance_30d_pct", "miner_issuance_30d_pct", "pct", "DERIVED", cm_ts),
    ):
        put("onchain", f"onchain.nav_cm.{key_name}", num_or_none(oc.get(fld)), unit, f"onchain.{fld}", epi, ts, "onchain_daily", scope="coinmetrics_btc")

    for key_name, fld, unit, epi, ts in (
        ("mvrv_z_score", "mvrv_z_score", "z_score", "DERIVED", alg_ts),
        ("sth_realized_price_usd", "sth_realized_price_usd", "USD", "OBSERVED", alg_ts),
        ("sopr", "sopr", "ratio", "OBSERVED", sopr_ts),
        ("asopr", "asopr", "ratio", "OBSERVED", sopr_ts),
        ("sth_sopr", "sth_sopr", "ratio", "OBSERVED", sopr_ts),
        ("lth_sopr", "lth_sopr", "ratio", "OBSERVED", sopr_ts),
    ):
        put("onchain", f"onchain.nav_algoros.{key_name}", num_or_none(oc.get(fld)), unit, f"onchain.{fld}", epi, ts, "onchain_daily", scope="algoros_btc")

    for key_name, fld, unit, ts in (
        ("exchange_netflow_btc", "exchange_netflow", "BTC", ex_net_ts),
        ("whale_to_exchange_btc", "whale_to_exchange_btc", "BTC", kote_ts),
        ("exchange_whale_ratio", "exchange_whale_ratio", "ratio", kote_ts),
        ("nupl", "nupl", "ratio", kote_ts),
        ("supply_in_profit_pct", "supply_in_profit_pct", "pct", sip_ts),
        ("rp_2y_usd", "rp_2y_usd", "USD", kote_ts),
    ):
        put("onchain", f"onchain.nav_kote.{key_name}", num_or_none(oc.get(fld)), unit, f"onchain.{fld}", "OBSERVED", ts, "onchain_daily", scope="kote_btc")

    # --- 5. FLOWS ---
    fl = p.get("flows") if isinstance(p.get("flows"), dict) else {}
    etf = fl.get("us_spot_etf_netflow_usd") if isinstance(fl.get("us_spot_etf_netflow_usd"), dict) else {}
    etf_ts = epoch_seconds(etf.get("ts"))
    excludes = str_list(etf.get("excludes"))
    etf_notes = [f"excludes:{','.join(excludes)}"] if excludes else None
    etf_scope = "us_spot_btc_etf_cmc"
    for win, kname in (("1d", "etf_netflow_1d_usd"), ("5d", "etf_netflow_5d_usd"), ("20d", "etf_netflow_20d_usd")):
        put("flows", f"flows.nav.{kname}", num_or_none(etf.get(win)), "USD", f"flows.us_spot_etf_netflow_usd.{win}", "OBSERVED", etf_ts, "tradfi_bday", scope=etf_scope, notes=etf_notes)
    put("flows", "flows.nav.etf_window_20d_end", str_or_none(etf.get("window_20d_end")), "date_utc", "flows.us_spot_etf_netflow_usd.window_20d_end", "OBSERVED", etf_ts, "tradfi_bday", scope=etf_scope, notes=etf_notes)

    sc = fl.get("stablecoin_pegged_usd") if isinstance(fl.get("stablecoin_pegged_usd"), dict) else {}
    sc_ts = epoch_seconds(sc.get("ts"))
    for fld, kname, unit, epi in (
        ("supply_usd", "stablecoin_pegged_usd", "USD", "OBSERVED"),
        ("change_7d_pct", "stablecoin_change_7d_pct", "pct", "DERIVED"),
        ("change_7d_usd", "stablecoin_change_7d_usd", "USD", "DERIVED"),
        ("change_30d_pct", "stablecoin_change_30d_pct", "pct", "DERIVED"),
        ("change_30d_usd", "stablecoin_change_30d_usd", "USD", "DERIVED"),
    ):
        put("flows", f"flows.nav.{kname}", num_or_none(sc.get(fld)), unit, f"flows.stablecoin_pegged_usd.{fld}", epi, sc_ts, "onchain_daily", scope="all_stablecoins_pegged")

    # --- 6. MACRO ---
    mc = p.get("macro") if isinstance(p.get("macro"), dict) else {}
    for mname, k_val, k_chg, unit, scope_str in (
        ("us10y", "us10y_pct", "us10y_chg_5d_pct", "pct", "yahoo_tnx"),
        ("real10y", "real10y_pct", "real10y_chg_5d_pct", "pct", "fred_dfii10"),
        ("dxy", "dxy", "dxy_chg_5d_pct", "index_pts", "yahoo_dxy"),
        ("vix", "vix", "vix_chg_5d_pct", "index_pts", "yahoo_vix"),
        ("spx", "spx", "spx_chg_5d_pct", "index_pts", "yahoo_spx"),
    ):
        obj = mc.get(mname) if isinstance(mc.get(mname), dict) else {}
        mts = epoch_seconds(obj.get("ts"))
        mnotes = ["provisional_bar"] if obj.get("provisional") is True else None
        put("macro", f"macro.nav.{k_val}", num_or_none(obj.get("value")), unit, f"macro.{mname}.value", "OBSERVED", mts, "tradfi_bday", scope=scope_str, notes=mnotes)
        put("macro", f"macro.nav.{k_chg}", num_or_none(obj.get("change_5d_pct")), "pct", f"macro.{mname}.change_5d_pct", "DERIVED", mts, "tradfi_bday", scope=scope_str, notes=mnotes)

    liq = mc.get("liquidity_and_credit") if isinstance(mc.get("liquidity_and_credit"), dict) else {}
    walcl_ts = epoch_seconds(liq.get("walcl_ts"))
    tga_ts = epoch_seconds(liq.get("tga_ts"))
    rrp_ts = epoch_seconds(liq.get("rrp_ts"))
    hy_ts = epoch_seconds(liq.get("hy_oas_ts"))
    ecb_ts = epoch_seconds(liq.get("ecb_dfr_ts"))
    netliq_ts = min([x for x in (walcl_ts, tga_ts, rrp_ts) if x is not None], default=None)
    put("macro", "macro.nav.net_liquidity_usd_b", num_or_none(liq.get("net_liquidity_usd_b")), "usd_b", "macro.liquidity_and_credit.net_liquidity_usd_b", "DERIVED", netliq_ts, "weekly", scope="fred_us_net_liquidity")
    put("macro", "macro.nav.walcl_usd_b", num_or_none(liq.get("walcl_usd_b")), "usd_b", "macro.liquidity_and_credit.walcl_usd_b", "OBSERVED", walcl_ts, "weekly", scope="fred_walcl")
    put("macro", "macro.nav.tga_usd_b", num_or_none(liq.get("tga_usd_b")), "usd_b", "macro.liquidity_and_credit.tga_usd_b", "OBSERVED", tga_ts, "weekly", scope="fred_wtregen")
    put("macro", "macro.nav.rrp_usd_b", num_or_none(liq.get("rrp_usd_b")), "usd_b", "macro.liquidity_and_credit.rrp_usd_b", "OBSERVED", rrp_ts, "tradfi_bday", scope="fred_rrpontsyd")
    put("macro", "macro.nav.hy_oas_pct", num_or_none(liq.get("hy_oas_pct")), "pct", "macro.liquidity_and_credit.hy_oas_pct", "OBSERVED", hy_ts, "tradfi_bday", scope="fred_bamlh0a0hym2")
    put("macro", "macro.nav.ecb_dfr_pct", num_or_none(liq.get("ecb_dfr_pct")), "pct", "macro.liquidity_and_credit.ecb_dfr_pct", "OBSERVED", ecb_ts, "weekly", scope="fred_ecb_dfr")

    corr = mc.get("btc_spx_corr") if isinstance(mc.get("btc_spx_corr"), dict) else {}
    put("macro", "macro.nav.btc_spx_corr_60d", num_or_none(corr.get("value")), "ratio", "macro.btc_spx_corr.value", "DERIVED", epoch_seconds(mc.get("ts")) or d1_ts, "tradfi_bday", scope="btc_vs_spx_60d")

    fg = mc.get("fear_greed") if isinstance(mc.get("fear_greed"), dict) else {}
    fg_val = num_or_none(fg.get("value"))
    # Numeric only — classification label omitted for strict neutrality.
    put("macro", "macro.nav.fear_greed_index", int(fg_val) if (fg_val is not None and is_finite_number(fg_val)) else None, "index_0_100", "macro.fear_greed.value", "ESTIMATED", epoch_seconds(fg.get("ts")), "onchain_daily", scope="alternative_me")

    cyc_ts = epoch_seconds(mc.get("cycle_ts"))
    put("macro", "macro.nav.power_law_gap_pct", num_or_none(mc.get("power_law_gap_pct")), "pct", "macro.power_law_gap_pct", "DERIVED", cyc_ts, "onchain_daily", scope="kote_btc")
    put("macro", "macro.nav.btc_gold_z52", num_or_none(mc.get("btc_gold_z52")), "z_score", "macro.btc_gold_z52", "DERIVED", d1_ts or cyc_ts, "tradfi_bday", scope="derived_252d_btc_yahoo_gold")

    ucal = mc.get("usd_calendar") if isinstance(mc.get("usd_calendar"), dict) else {}
    ucal_ts = epoch_seconds(ucal.get("fetched_ts"))
    next_hi_ts = epoch_seconds(ucal.get("next_high_ts"))
    put("macro", "macro.nav.usd_calendar_status", str_or_none(ucal.get("status")), "label_neutral", "macro.usd_calendar.status", "OBSERVED", ucal_ts, "live_snapshot", scope="forexfactory_usd", inherit_spoke_stale=True)
    put("macro", "macro.nav.usd_calendar_next_high_title", str_or_none(ucal.get("next_high_title")), "text_upstream", "macro.usd_calendar.next_high_title", "OBSERVED", ucal_ts, "event_schedule", scope="forexfactory_usd", verbatim=True)
    from btc_packet_hub.timefmt import to_iso_utc
    put("macro", "macro.nav.usd_calendar_next_high_utc", to_iso_utc(next_hi_ts), "iso_utc", "macro.usd_calendar.next_high_ts", "OBSERVED", ucal_ts, "event_schedule", scope="forexfactory_usd")

    cat = mc.get("catalyst_schedule") if isinstance(mc.get("catalyst_schedule"), dict) else {}
    shock = cat.get("shock_flag") if isinstance(cat.get("shock_flag"), dict) else {}
    put("macro", "macro.nav.catalyst_shock_active", shock.get("active") if isinstance(shock.get("active"), bool) else None, "flag", "macro.catalyst_schedule.shock_flag.active", "OBSERVED", built_ts, "live_snapshot", scope="curated_local", inherit_spoke_stale=True)

    # --- 7. NETWORK ---
    nw = p.get("network") if isinstance(p.get("network"), dict) else {}
    nw_ts = epoch_seconds(nw.get("ts"))
    fees = nw.get("fees_sat_vb") if isinstance(nw.get("fees_sat_vb"), dict) else {}
    mp = nw.get("mempool") if isinstance(nw.get("mempool"), dict) else {}
    mn = nw.get("mining") if isinstance(nw.get("mining"), dict) else {}
    tc = nw.get("tip_canary") if isinstance(nw.get("tip_canary"), dict) else {}
    nw_scope = "bitcoin_mainnet"

    for fkey in ("fastest", "half_hour", "hour", "economy", "minimum"):
        put("network", f"network.nav.fee_{fkey}_sat_vb", num_or_none(fees.get(fkey)), "sat_vb", f"network.fees_sat_vb.{fkey}", "OBSERVED", nw_ts, "live_snapshot", scope=nw_scope, inherit_spoke_stale=True)
    put("network", "network.nav.mempool_tx_count", num_or_none(mp.get("tx_count")), "count", "network.mempool.tx_count", "OBSERVED", nw_ts, "live_snapshot", scope=nw_scope, inherit_spoke_stale=True)
    put("network", "network.nav.mempool_vsize_mb", num_or_none(mp.get("vsize_mb")), "mb", "network.mempool.vsize_mb", "OBSERVED", nw_ts, "live_snapshot", scope=nw_scope, inherit_spoke_stale=True)
    put("network", "network.nav.mempool_total_fee_btc", num_or_none(mp.get("total_fee_btc")), "BTC", "network.mempool.total_fee_btc", "OBSERVED", nw_ts, "live_snapshot", scope=nw_scope, inherit_spoke_stale=True)

    put("network", "network.nav.difficulty_progress_pct", num_or_none(mn.get("difficulty_progress_pct")), "pct", "network.mining.difficulty_progress_pct", "DERIVED", nw_ts, "live_snapshot", scope=nw_scope, inherit_spoke_stale=True)
    put("network", "network.nav.difficulty_est_change_pct", num_or_none(mn.get("difficulty_est_change_pct")), "pct", "network.mining.difficulty_est_change_pct", "ESTIMATED", nw_ts, "live_snapshot", scope=nw_scope, inherit_spoke_stale=True)
    put("network", "network.nav.difficulty_remaining_blocks", num_or_none(mn.get("difficulty_remaining_blocks")), "blocks", "network.mining.difficulty_remaining_blocks", "OBSERVED", nw_ts, "live_snapshot", scope=nw_scope, inherit_spoke_stale=True)
    put("network", "network.nav.difficulty_retarget_eta_utc", str_or_none(mn.get("difficulty_retarget_eta_utc")), "iso_utc", "network.mining.difficulty_retarget_eta_utc", "ESTIMATED", nw_ts, "live_snapshot", scope=nw_scope, inherit_spoke_stale=True)
    put("network", "network.nav.avg_block_time_sec", num_or_none(mn.get("avg_block_time_sec")), "sec", "network.mining.avg_block_time_sec", "DERIVED", nw_ts, "live_snapshot", scope=nw_scope, inherit_spoke_stale=True)
    put("network", "network.nav.hashrate_eh_s", num_or_none(mn.get("hashrate_eh_s_latest")), "eh_s", "network.mining.hashrate_eh_s_latest", "ESTIMATED", nw_ts, "live_snapshot", scope=nw_scope, inherit_spoke_stale=True)
    put("network", "network.nav.hashrate_30d_change_pct", num_or_none(mn.get("hashrate_eh_s_30d_change_pct")), "pct", "network.mining.hashrate_eh_s_30d_change_pct", "ESTIMATED", nw_ts, "live_snapshot", scope=nw_scope, inherit_spoke_stale=True)

    tip_split = tc.get("split_alert") is True
    h_diff = num_or_none(tc.get("height_diff"))
    hashes_match = tc.get("hashes_match") if isinstance(tc.get("hashes_match"), bool) else None
    tip_conflict = None
    if tip_split or (h_diff is not None and h_diff != 0) or (hashes_match is False):
        tip_conflict = "tip_divergence_mempool_vs_blockstream"

    put("network", "network.nav.tip_mempool_height", num_or_none(tc.get("mempool_height")), "block_height", "network.tip_canary.mempool_height", "OBSERVED", nw_ts, "live_snapshot", scope="mempool_space", inherit_spoke_stale=True, conflict_reason=tip_conflict)
    put("network", "network.nav.tip_blockstream_height", num_or_none(tc.get("blockstream_height")), "block_height", "network.tip_canary.blockstream_height", "OBSERVED", nw_ts, "live_snapshot", scope="blockstream_info", inherit_spoke_stale=True, conflict_reason=tip_conflict)
    put("network", "network.nav.tip_height_diff", h_diff, "blocks", "network.tip_canary.height_diff", "DERIVED", nw_ts, "live_snapshot", scope=nw_scope, inherit_spoke_stale=True, conflict_reason=tip_conflict)
    put("network", "network.nav.tip_hashes_match", hashes_match, "flag", "network.tip_canary.hashes_match", "DERIVED", nw_ts, "live_snapshot", scope=nw_scope, inherit_spoke_stale=True, conflict_reason=tip_conflict)
    put("network", "network.nav.tip_split_alert", tc.get("split_alert") if isinstance(tc.get("split_alert"), bool) else None, "flag", "network.tip_canary.split_alert", "DERIVED", nw_ts, "live_snapshot", scope=nw_scope, inherit_spoke_stale=True, conflict_reason=tip_conflict)

    # Spoke health rollup
    all_metrics: dict[str, dict[str, Any]] = {}
    for sec_d in sections.values():
        all_metrics.update(sec_d)
    counts = count_statuses(all_metrics)

    partial = bool(complete is not True or gaps or bad_sections)
    if payload is None:
        spoke_status = "OFFLINE"
    elif spoke_stale:
        spoke_status = "STALE"
        if partial:
            secondary.append("DEGRADED")
    elif partial:
        spoke_status = "DEGRADED"
    else:
        spoke_status = "OK"

    health = make_spoke_health(
        spoke_id="p02",
        name=src_cfg["name"],
        enabled=True,
        required=bool(src_cfg.get("required", True)),
        status=spoke_status,
        secondary_statuses=secondary,
        fetch_error=fetch_error,
        urls=[src_cfg["metrics_url"]],
        upstream_schema_version=str_or_none(p.get("schema_version")),
        upstream_version_or_batch=int(p["pack_no"]) if is_finite_number(p.get("pack_no")) else None,
        built_ts=built_ts,
        now_ts=now_ts,
        max_age_h=max_age_h,
        upstream_complete=complete,
        upstream_gaps=gaps,
        metrics_counts=counts,
        reasons=reasons,
    )
    return health, sections
