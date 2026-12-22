"""In-memory tests for M1 read-only MCP PacketService + path guard."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_collectors import _build

from btc_packet_hub.fetcher import write_json_atomic
from btc_packet_hub.mcp_server import PacketService


def _write_sample(tmp_path: Path, bundle: dict) -> Path:
    pkt = _build(bundle)
    out = tmp_path / "master_packet_v1.json"
    write_json_atomic(out, pkt)
    return out


def test_mcp_service_tools(tmp_path: Path, primary_bundle: dict) -> None:
    path = _write_sample(tmp_path, primary_bundle)
    svc = PacketService(path, allow_dir=tmp_path)

    full = svc.get_snapshot()
    assert full["schema_name"] == "master_packet_v1"

    sec = svc.get_snapshot(section="derivs")
    assert sec["section"] == "derivs"
    assert "derivs.okx.perp_cvd_1h_btc" in sec["data"]

    bad_sec = svc.get_snapshot(section="nonexistent")
    assert bad_sec["error"] == "unknown_section"

    m = svc.get_metric("spot_flow.binance.spot_cvd_15m_btc")
    assert m["key"] == "spot_flow.binance.spot_cvd_15m_btc"
    assert m["spoke"]["id"] == "binance_spot"

    nf = svc.get_metric("spot_flow.binance.spot_cvd_15m_bt")
    assert nf["error"] == "metric_not_found"
    assert "spot_flow.binance.spot_cvd_15m_btc" in nf["suggestions"]

    hlth = svc.get_health()
    assert hlth["hub_status"] in ("OK", "DEGRADED", "OFFLINE")
    assert "cross_checks_summary" in hlth

    listed = svc.list_metrics(section="derivs", prefix="derivs.okx.perp_cvd_")
    assert listed["count"] == 7


def test_mcp_path_traversal_blocked(tmp_path: Path) -> None:
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    outside = tmp_path / "outside.json"
    outside.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError):
        PacketService(outside, allow_dir=allowed)
