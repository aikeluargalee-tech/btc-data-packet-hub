"""Fail-closed isolation tests for standalone M1."""

from __future__ import annotations

from conftest import NOW_TS
from test_collectors import _build


def test_offline_okx_does_not_poison_binance_or_deribit(primary_bundle: dict) -> None:
    # The generic fixture generates each interval independently and conflicts on OHLC.
    from test_zones import make_raw
    primary_bundle["binance_spot"] = make_raw()
    primary_bundle["okx_market"] = {}
    pkt = _build(primary_bundle)
    assert pkt["spokes"]["binance_spot"]["collection_status"] == "OK"
    assert pkt["spokes"]["binance_spot"]["status"] == "DEGRADED"
    assert pkt["spokes"]["binance_spot"]["completeness_status"] == "INCOMPLETE"
    assert any(r.startswith("required_metric_gaps:") for r in pkt["spokes"]["binance_spot"]["reasons"])
    assert pkt["spokes"]["deribit_options"]["collection_status"] == "OK"
    assert pkt["spokes"]["deribit_options"]["status"] != "OFFLINE"
    assert pkt["spokes"]["okx_market"]["status"] == "OFFLINE"
    assert pkt["sections"]["derivs"]["derivs.okx.oi_usd"]["value"] is None
    assert pkt["sections"]["derivs"]["derivs.okx.oi_usd"]["status"] == "MISSING"
    assert pkt["hub_status"] == "DEGRADED"
    assert pkt["complete"] is False


def test_all_required_collectors_offline_returns_valid_offline_packet() -> None:
    from btc_packet_hub.normalize import build_master_packet
    pkt = build_master_packet(
        binance_raw={},
        spot_venues_raw={},
        okx_raw={},
        deribit_raw={},
        network_raw={},
        onchain_macro_raw={},
        news_raw={},
        now_ts=NOW_TS,
    )
    assert pkt["hub_status"] == "OFFLINE"
    assert pkt["complete"] is False


def test_tip_split_alert_marks_conflict(primary_bundle: dict) -> None:
    primary_bundle["bitcoin_network"]["bs_height"] = "981205"
    pkt = _build(primary_bundle)
    assert pkt["sections"]["network"]["network.canary.tip_split_alert"]["value"] is True
    assert pkt["sections"]["network"]["network.canary.tip_split_alert"]["status"] == "CONFLICT"
    assert pkt["spokes"]["bitcoin_network"]["status"] == "DEGRADED"


def test_future_timestamp_marks_conflict(primary_bundle: dict) -> None:
    primary_bundle["okx_market"]["swap_ticker"]["data"][0]["ts"] = str((int(NOW_TS) + 3600) * 1000)
    pkt = _build(primary_bundle)
    assert pkt["sections"]["derivs"]["derivs.okx.perp_price_usd"]["status"] == "CONFLICT"
