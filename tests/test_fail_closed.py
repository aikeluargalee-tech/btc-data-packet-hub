"""Fail-closed isolation tests: missing/stale/offline spokes and conflicts."""

from __future__ import annotations

from btc_packet_hub.normalize import build_master_packet


def test_offline_p17_does_not_poison_healthy_p02(clone_raw: dict) -> None:
    # Anchor now right after P02 built_ts (1797902482) so P02 is fresh.
    now_ts = 1797902600.0
    pkt = build_master_packet(
        p02_payload=clone_raw["p02"],
        p17_payload=None,
        p17_error="HTTP 503",
        p07_status=clone_raw["p07_status"],
        p07_health=clone_raw["p07_health"],
        p07_latest=clone_raw["p07_latest"],
        now_ts=now_ts,
        include_p03=False,
    )
    assert pkt["spokes"]["p02"]["status"] == "OK"
    assert pkt["sections"]["spot_flow"]["spot_flow.nav.live_spot_ref_usd"]["status"] == "OK"
    assert pkt["spokes"]["p17"]["status"] == "OFFLINE"
    assert pkt["sections"]["derivs"]["derivs.p17.oi_usd"]["value"] is None
    assert pkt["sections"]["derivs"]["derivs.p17.oi_usd"]["status"] == "MISSING"
    assert pkt["hub_status"] == "DEGRADED"
    assert pkt["complete"] is False


def test_all_required_spokes_offline_returns_valid_offline_packet() -> None:
    pkt = build_master_packet(
        p02_error="Network down",
        p17_error="Network down",
        p07_errors={"status": "down", "health": "down", "latest": "down"},
        include_p03=False,
        now_ts=1797912000.0,
    )
    assert pkt["hub_status"] == "OFFLINE"
    assert pkt["complete"] is False
    assert pkt["spokes"]["p03"]["status"] == "DISABLED"


def test_tip_split_alert_marks_conflict(clone_raw: dict) -> None:
    clone_raw["p02"]["network"]["tip_canary"]["split_alert"] = True
    clone_raw["p02"]["network"]["tip_canary"]["height_diff"] = 2
    clone_raw["p02"]["network"]["tip_canary"]["hashes_match"] = False
    pkt = build_master_packet(p02_payload=clone_raw["p02"], now_ts=1797902600.0, include_p03=False)
    assert pkt["sections"]["network"]["network.nav.tip_split_alert"]["status"] == "CONFLICT"
    assert pkt["sections"]["network"]["network.nav.tip_mempool_height"]["status"] == "CONFLICT"


def test_future_timestamp_marks_conflict(clone_raw: dict) -> None:
    clone_raw["p02"]["spot_flow"]["ts"] = 1797902600 + 3600
    pkt = build_master_packet(p02_payload=clone_raw["p02"], now_ts=1797902600.0, include_p03=False)
    assert pkt["sections"]["spot_flow"]["spot_flow.nav.live_spot_ref_usd"]["status"] == "CONFLICT"


def test_volume_profile_ordering_violation_marks_conflict(clone_raw: dict) -> None:
    clone_raw["p02"]["structure"]["volume_profile"]["poc"] = 999999.0
    pkt = build_master_packet(p02_payload=clone_raw["p02"], now_ts=1797902600.0, include_p03=False)
    assert pkt["sections"]["structure"]["structure.nav.vp30d_poc_usd"]["status"] == "CONFLICT"
