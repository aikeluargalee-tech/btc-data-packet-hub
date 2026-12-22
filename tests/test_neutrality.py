"""Zero-judgement neutrality tests."""

from __future__ import annotations

from btc_packet_hub.neutrality import find_judgement_terms, scan_packet_neutrality
from btc_packet_hub.normalize import build_master_packet


def test_scanner_catches_banned_terms() -> None:
    assert "bullish" in find_judgement_terms("Strong bullish breakout")
    assert "long buildup" in find_judgement_terms("long_buildup")
    assert "bear" in find_judgement_terms("layer_t_bear")
    assert "extreme fear" in find_judgement_terms("Extreme Fear")
    assert "buy" in find_judgement_terms("buy_signal")
    assert "sell" in find_judgement_terms("should sell now")
    assert find_judgement_terms("timestamp_ok_btc_all_venues") == []
    assert find_judgement_terms("derivs.p17.taker_buy_pct") == []


def test_full_packet_passes_zero_judgement_lint(fixtures_raw: dict) -> None:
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
    violations = scan_packet_neutrality(pkt)
    assert violations == [], f"Judgement violations found: {violations}"
