"""Schema & envelope invariant tests."""

from __future__ import annotations

from btc_packet_hub.cli import validate_packet
from btc_packet_hub.fetcher import validate_public_https_url
from btc_packet_hub.normalize import build_master_packet


def test_validate_packet_passes_and_index_resolves(fixtures_raw: dict) -> None:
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
    assert validate_packet(pkt) == []
    assert pkt["pack_no"] == 1
    bad = dict(pkt, pack_no=0)
    assert any("pack_no" in e for e in validate_packet(bad))
    assert len(pkt["metrics_index"]) > 150
    for key, pointer in pkt["metrics_index"].items():
        assert pointer.startswith("/")
        node = pkt
        for part in pointer.lstrip("/").split("/"):
            node = node[part]
        assert isinstance(node, dict) and "value" in node and "status" in node, f"Broken index for {key}"


def test_public_https_url_guard() -> None:
    assert validate_public_https_url("https://aikeluargalee-tech.github.io/BTC-AI-Navigator/metrics.json")[0] is True
    assert validate_public_https_url("http://127.0.0.1:8787/snap")[0] is False
    assert validate_public_https_url("https://127.0.0.1:8787/snap")[0] is False
    assert validate_public_https_url("https://localhost/data.json")[0] is False
    assert validate_public_https_url("https://user:pass@example.com/data.json")[0] is False
