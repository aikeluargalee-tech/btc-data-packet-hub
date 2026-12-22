"""Tests for non-blending and timing-gated cross-vendor drift checks."""

from __future__ import annotations

from btc_packet_hub.normalize import build_master_packet


def test_coinglass_crosscheck_keeps_both_values_and_flags_drift(clone_raw: dict) -> None:
    # Align timestamps so checks run within gap window.
    p02_cg_ts = int(clone_raw["p02"]["derivs"]["coinglass_btc_global"]["ts"])
    clone_raw["p17"]["snapshot"]["src_ts"] = (p02_cg_ts + 300) * 1000
    # Force a +10% OI drift while leaving NAV untouched.
    nav_oi = clone_raw["p02"]["derivs"]["coinglass_btc_global"]["global_oi_usd"]
    clone_raw["p17"]["snapshot"]["oi"] = round(nav_oi * 1.10, 2)

    pkt = build_master_packet(
        p02_payload=clone_raw["p02"],
        p17_payload=clone_raw["p17"],
        now_ts=p02_cg_ts + 600,
        include_p03=False,
    )
    # Raw vendor values remain unblended.
    assert pkt["sections"]["derivs"]["derivs.nav_cg.oi_usd"]["value"] == nav_oi
    assert pkt["sections"]["derivs"]["derivs.p17.oi_usd"]["value"] == round(nav_oi * 1.10, 2)

    oi_xc = next(x for x in pkt["cross_checks"] if x["id"] == "cg_oi_usd")
    assert oi_xc["status"] == "CONFLICT"
    assert abs(oi_xc["diff_pct"] - 10.0) < 0.1
    assert "crosscheck:cg_oi_usd:CONFLICT" in pkt["gaps"]


def test_crosscheck_skips_when_timestamp_gap_exceeds_limit(clone_raw: dict) -> None:
    p02_cg_ts = int(clone_raw["p02"]["derivs"]["coinglass_btc_global"]["ts"])
    clone_raw["p17"]["snapshot"]["src_ts"] = (p02_cg_ts + 10 * 3600) * 1000
    pkt = build_master_packet(
        p02_payload=clone_raw["p02"],
        p17_payload=clone_raw["p17"],
        now_ts=p02_cg_ts + 10 * 3600 + 60,
        include_p03=False,
    )
    oi_xc = next(x for x in pkt["cross_checks"] if x["id"] == "cg_oi_usd")
    assert oi_xc["status"] == "SKIPPED_GAP"


def test_no_all_crypto_vs_btc_only_crosschecks(fixtures_raw: dict) -> None:
    pkt = build_master_packet(
        p02_payload=fixtures_raw["p02"],
        p17_payload=fixtures_raw["p17"],
        now_ts=1797912000.0,
        include_p03=False,
    )
    for xc in pkt["cross_checks"]:
        assert "cmc_liq" not in xc["left_key"] and "cmc_liq" not in xc["right_key"]
        assert "cmc_funding" not in xc["left_key"] and "cmc_funding" not in xc["right_key"]
        assert "supply_in_profit" not in xc["left_key"] and "share_volume_in_profit" not in xc["right_key"]
