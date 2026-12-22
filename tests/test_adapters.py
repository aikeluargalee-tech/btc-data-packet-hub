"""Tests for P02, P17, P07, and P03 adapters catching live schema traps."""

from __future__ import annotations

from btc_packet_hub.normalize import build_master_packet
from conftest import FRESH_NOW_TS


def test_p17_oi_mcap_percentile_and_etf_separation(fixtures_raw: dict) -> None:
    pkt = build_master_packet(
        p02_payload=fixtures_raw["p02"],
        p17_payload=fixtures_raw["p17"],
        p07_status=fixtures_raw["p07_status"],
        p07_health=fixtures_raw["p07_health"],
        p07_latest=fixtures_raw["p07_latest"],
        p03_pack=fixtures_raw["p03_pack"],
        p03_metrics=fixtures_raw["p03_metrics"],
        now_ts=FRESH_NOW_TS,
    )
    dv = pkt["sections"]["derivs"]
    assert dv["derivs.p17.oi_mcap_percentile"]["unit"] == "percentile_0_100"
    assert dv["derivs.p17.oi_mcap_percentile"]["value"] == 96.0
    assert "derivs.p17.oi_mcap_pct" not in dv
    assert "derivs.p17.regime" not in dv

    fl = pkt["sections"]["flows"]
    assert fl["flows.p17.etf_netflow_1d_usd"]["status"] == "MISSING"
    assert fl["flows.p17.etf_netflow_1d_usd"]["value"] is None
    assert fl["flows.p17.etf_netflow_reported_1d_usd"]["value"] == -114600000.0
    assert fl["flows.p17.etf_netflow_reported_1d_usd"]["epistemic_class"] == "ESTIMATED"

    oc = pkt["sections"]["onchain"]
    ratio = oc["onchain.p17.share_volume_in_profit_ratio"]
    assert ratio["unit"] == "ratio"
    assert 0.0 <= ratio["value"] <= 1.0
    assert "provider_last_point_may_revise" in ratio["notes"]
    assert oc["onchain.p17.transfer_count"]["unit"] == "count"
    assert "onchain.p17.miner_netflow_btc_pctl_1y" in oc


def test_p02_per_metric_timestamps_and_scope(fixtures_raw: dict) -> None:
    pkt = build_master_packet(
        p02_payload=fixtures_raw["p02"],
        p17_payload=fixtures_raw["p17"],
        p07_status=fixtures_raw["p07_status"],
        p07_health=fixtures_raw["p07_health"],
        p07_latest=fixtures_raw["p07_latest"],
        now_ts=FRESH_NOW_TS,
        include_p03=False,
    )
    # CoinMetrics daily timestamp differs from build_ts.
    cm_mvrv = pkt["sections"]["onchain"]["onchain.nav_cm.mvrv"]
    live_spot = pkt["sections"]["spot_flow"]["spot_flow.nav.live_spot_ref_usd"]
    assert cm_mvrv["as_of_utc"] != live_spot["as_of_utc"]

    # Non-BTC scopes preserved explicitly.
    assert pkt["sections"]["derivs"]["derivs.nav.cmc_funding_8h_avg_pct"]["scope"] == "all_crypto_mcap_gte_50m"
    assert pkt["sections"]["derivs"]["derivs.nav.cmc_liq_total_24h_usd"]["scope"] == "all_crypto"
    assert pkt["sections"]["derivs"]["derivs.nav.cmc_liq_total_24h_usd"]["epistemic_class"] == "ESTIMATED"

    # Fear & Greed classification text excluded.
    assert "macro.nav.fear_greed_classification" not in pkt["sections"]["macro"]
    assert pkt["sections"]["macro"]["macro.nav.fear_greed_index"]["value"] == 12
    assert "provisional_bar" in pkt["sections"]["macro"]["macro.nav.dxy"]["notes"]


def test_p07_partitions_future_scheduled_items(fixtures_raw: dict) -> None:
    pkt = build_master_packet(
        p02_payload=fixtures_raw["p02"],
        p17_payload=fixtures_raw["p17"],
        p07_status=fixtures_raw["p07_status"],
        p07_health=fixtures_raw["p07_health"],
        p07_latest=fixtures_raw["p07_latest"],
        now_ts=FRESH_NOW_TS,
        include_p03=False,
    )
    news = pkt["sections"]["news"]
    assert len(news["scheduled_future_items"]) >= 1
    assert all(x["verification_status"] == "NOT_VERIFIED_BY_COLLECTOR" for x in news["recent_items"])
    assert "bls_latest_numbers" in news["metrics"]["news.p07.failed_source_ids"]["value"]
    assert pkt["spokes"]["p07"]["status"] in ("STALE", "DEGRADED")


def test_p03_excludes_circular_etf_and_rejects_torn_read(clone_raw: dict) -> None:
    # Clean build excludes ETF flows & judgement labels.
    pkt = build_master_packet(
        p03_pack=clone_raw["p03_pack"],
        p03_metrics=clone_raw["p03_metrics"],
        now_ts=1797922000.0,
    )
    ref = pkt["sections"]["reference_p03"]
    assert "reference_p03.p03.live_price_okx_usd" in ref
    assert not any("etf" in k for k in ref)
    assert not any("verdict" in k for k in ref)

    # Torn read -> OFFLINE spoke + CONFLICT metrics.
    clone_raw["p03_pack"]["report_number"] = 999
    pkt_torn = build_master_packet(
        p03_pack=clone_raw["p03_pack"],
        p03_metrics=clone_raw["p03_metrics"],
        now_ts=1797922000.0,
    )
    assert pkt_torn["spokes"]["p03"]["status"] == "OFFLINE"
    assert pkt_torn["sections"]["reference_p03"]["reference_p03.p03.live_price_okx_usd"]["status"] == "CONFLICT"
