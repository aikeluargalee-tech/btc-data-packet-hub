"""Tests for M1 direct collectors: multi-TF Spot & Perp CVD, closed bars, news separation."""

from __future__ import annotations

from conftest import NOW_TS

from btc_packet_hub.normalize import build_master_packet


def _build(bundle: dict) -> dict:
    onm = dict(bundle["onchain_macro"])
    for fk in ("fred_dfii10", "fred_walcl", "fred_tga", "fred_rrp", "fred_hy"):
        if isinstance(onm.get(fk), str):
            onm[fk] = onm[fk].encode("utf-8")
    news_raw = {k: v.encode("utf-8") if isinstance(v, str) else None for k, v in bundle["news_rss"].items()}
    return build_master_packet(
        binance_raw=bundle["binance_spot"],
        spot_venues_raw=bundle["spot_venues"],
        okx_raw=bundle["okx_market"],
        deribit_raw=bundle["deribit_options"],
        network_raw=bundle["bitcoin_network"],
        onchain_macro_raw=onm,
        news_raw=news_raw,
        now_ts=NOW_TS,
    )


def test_multi_timeframe_spot_and_perp_cvd_present_and_closed_only(primary_bundle: dict) -> None:
    pkt = _build(primary_bundle)
    sf = pkt["sections"]["spot_flow"]
    dv = pkt["sections"]["derivs"]

    # Spot CVD across 15m, 1h, 4h, 24h, 7d, 30d (2*60 - 100 = +20/bar -> 15m=+20, 1h=+80; forming 99999 excluded!)
    assert sf["spot_flow.binance.spot_cvd_15m_btc"]["value"] == 20.0
    assert sf["spot_flow.binance.spot_cvd_1h_btc"]["value"] == 80.0
    for k in ("spot_cvd_1h_1hbars_btc", "spot_cvd_4h_btc", "spot_cvd_24h_btc", "spot_cvd_7d_btc", "spot_cvd_30d_btc"):
        assert sf[f"spot_flow.binance.{k}"]["status"] == "OK"

    # OKX Perp CVD across 15m, 1h, 4h, 24h, 7d, 30d (360-300 = +60/bar -> 15m=+60, 1h=+240; forming 999999 excluded!)
    assert dv["derivs.okx.perp_cvd_15m_btc"]["value"] == 60.0
    assert dv["derivs.okx.perp_cvd_1h_btc"]["value"] == 240.0
    for k in ("perp_cvd_1h_1hbars_btc", "perp_cvd_4h_btc", "perp_cvd_24h_btc", "perp_cvd_7d_btc", "perp_cvd_30d_btc"):
        assert dv[f"derivs.okx.{k}"]["status"] == "OK"


def test_structure_and_p01_compatible_features(primary_bundle: dict) -> None:
    pkt = _build(primary_bundle)
    st = pkt["sections"]["structure"]
    sf = pkt["sections"]["spot_flow"]
    for vp in ("vp24h", "vp7d", "vp30d"):
        assert st[f"structure.binance.{vp}_val_usd"]["value"] <= st[f"structure.binance.{vp}_poc_usd"]["value"] <= st[f"structure.binance.{vp}_vah_usd"]["value"]
    assert st["structure.binance.h1_support_72b_usd"]["status"] == "OK"
    assert st["structure.binance.h1_resistance_72b_usd"]["status"] == "OK"
    assert sf["spot_flow.binance.demand_absorption_proxy"]["epistemic_class"] == "ESTIMATED"


def test_news_rss_separates_future_items_and_marks_unverified(primary_bundle: dict) -> None:
    pkt = _build(primary_bundle)
    news = pkt["sections"]["news"]
    assert len(news["scheduled_future_items"]) >= 1
    assert all(x["verification_status"] == "NOT_VERIFIED_BY_COLLECTOR" for x in news["recent_items"])
