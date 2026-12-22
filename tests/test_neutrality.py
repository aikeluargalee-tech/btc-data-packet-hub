"""Zero-judgement neutrality & standalone independence tests for M1."""

from __future__ import annotations

from pathlib import Path

from test_collectors import _build

from btc_packet_hub.neutrality import find_judgement_terms, scan_packet_neutrality


def test_scanner_catches_banned_terms() -> None:
    assert "bullish" in find_judgement_terms("Strong bullish breakout")
    assert "long buildup" in find_judgement_terms("long_buildup")
    assert "bear" in find_judgement_terms("layer_t_bear")
    assert "extreme fear" in find_judgement_terms("Extreme Fear")
    assert "buy" in find_judgement_terms("buy_signal")
    assert "sell" in find_judgement_terms("should sell now")
    assert find_judgement_terms("timestamp_ok_btc_all_venues") == []
    assert find_judgement_terms("spot_flow.binance.last_1d_taker_buy_ratio_pct") == []


def test_full_packet_passes_zero_judgement_lint(primary_bundle: dict) -> None:
    pkt = _build(primary_bundle)
    assert scan_packet_neutrality(pkt) == []


def test_zero_upstream_project_dependencies() -> None:
    root = Path(__file__).resolve().parents[1]
    forbidden = (
        "BTC-AI-Navigator",
        "btc-coinglass-snapshot",
        "btc-news-radar",
        "BTC-GATE-Protocol",
        "p02_nav",
        "p17_coinglass",
        "p07_news",
        "p03_gate",
    )
    files = list((root / "src").rglob("*.py")) + [
        root / "config/contract_v1.json",
        root / "schema/master_packet_v1.schema.json",
        root / "index.html",
        root / "README.md",
        root / ".github/workflows/build.yml",
    ]
    hits: list[tuple[str, str]] = []
    for p in files:
        txt = p.read_text(encoding="utf-8")
        for term in forbidden:
            if term.lower() in txt.lower():
                hits.append((str(p.relative_to(root)), term))
    assert hits == [], f"Forbidden upstream project references remain: {hits}"
