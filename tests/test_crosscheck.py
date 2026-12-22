"""Tests for non-blending and timing-gated cross-venue drift checks in M1."""

from __future__ import annotations

from conftest import NOW_TS
from test_collectors import _build


def test_spot_crosscheck_keeps_both_values_and_flags_drift(primary_bundle: dict) -> None:
    primary_bundle["okx_market"]["spot_ticker"]["data"][0]["last"] = "49000.0"
    pkt = _build(primary_bundle)
    sf = pkt["sections"]["spot_flow"]
    assert sf["spot_flow.binance.spot_usd"]["value"] == 45200.0
    assert sf["spot_flow.okx.spot_usd"]["value"] == 49000.0

    xc = next(x for x in pkt["cross_checks"] if x["id"] == "spot_binance_vs_okx")
    assert xc["status"] == "CONFLICT"
    assert "crosscheck:spot_binance_vs_okx:CONFLICT" in pkt["gaps"]


def test_crosscheck_skips_when_timestamp_gap_exceeds_limit(primary_bundle: dict) -> None:
    primary_bundle["spot_venues"]["cb_ticker"]["time"] = "2026-12-22T11:00:00Z"
    pkt = _build(primary_bundle)
    xc = next(x for x in pkt["cross_checks"] if x["id"] == "spot_binance_vs_coinbase")
    assert xc["status"] == "SKIPPED_GAP"
