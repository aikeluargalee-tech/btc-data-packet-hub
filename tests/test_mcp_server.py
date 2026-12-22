"""In-memory tests for Phase 2 read-only MCP PacketService + path guard."""

from __future__ import annotations

from pathlib import Path

import pytest

from btc_packet_hub.fetcher import write_json_atomic
from btc_packet_hub.mcp_server import PacketService
from btc_packet_hub.normalize import build_master_packet


def _write_sample(tmp_path: Path, fixtures_raw: dict) -> Path:
    pkt = build_master_packet(
        p02_payload=fixtures_raw["p02"],
        p17_payload=fixtures_raw["p17"],
        p07_status=fixtures_raw["p07_status"],
        p07_health=fixtures_raw["p07_health"],
        p07_latest=fixtures_raw["p07_latest"],
        p03_pack=fixtures_raw["p03_pack"],
        p03_metrics=fixtures_raw["p03_metrics"],
        now_ts=1797912000.0,
    )
    out = tmp_path / "master_packet_v1.json"
    write_json_atomic(out, pkt)
    return out


def test_mcp_service_tools(tmp_path: Path, fixtures_raw: dict) -> None:
    path = _write_sample(tmp_path, fixtures_raw)
    svc = PacketService(path, allow_dir=tmp_path)

    full = svc.get_snapshot()
    assert full["schema_name"] == "master_packet_v1"

    sec = svc.get_snapshot(section="derivs")
    assert sec["section"] == "derivs"
    assert "derivs.p17.oi_usd" in sec["data"]

    bad_sec = svc.get_snapshot(section="nonexistent")
    assert bad_sec["error"] == "unknown_section"

    m = svc.get_metric("derivs.p17.oi_usd")
    assert m["key"] == "derivs.p17.oi_usd"
    assert m["spoke"]["id"] == "p17"
    assert any(xc["id"] == "cg_oi_usd" for xc in m["cross_checks"])

    nf = svc.get_metric("derivs.p17.oi_us")
    assert nf["error"] == "metric_not_found"
    assert "derivs.p17.oi_usd" in nf["suggestions"]

    hlth = svc.get_health()
    assert hlth["hub_status"] in ("OK", "DEGRADED", "OFFLINE")
    assert "cross_checks_summary" in hlth

    listed = svc.list_metrics(section="flows", prefix="flows.p17.")
    assert listed["count"] == 2


def test_mcp_path_traversal_blocked(tmp_path: Path) -> None:
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    outside = tmp_path / "outside.json"
    outside.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError):
        PacketService(outside, allow_dir=allowed)
