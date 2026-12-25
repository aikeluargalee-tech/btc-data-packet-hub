"""Tests for M1 Wave 2 intraday engine (1m/3m/5m/15m, history_1m, OKX taker_5m, CCAM, EAC)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from btc_packet_hub import intraday
from btc_packet_hub.cli import validate_packet
from btc_packet_hub.collectors.derivs import collect_okx_market
from btc_packet_hub.collectors.spot import collect_binance_spot
from btc_packet_hub.neutrality import scan_packet_neutrality
from btc_packet_hub.normalize import build_master_packet, load_contract

SCHEMA_PATH = Path(__file__).resolve().parents[1] / "schema" / "master_packet_v1.schema.json"


def _bin_1m_raw(start_s: int, n: int, base_px: float = 50000.0, vol: float = 10.0, tbv: float = 5.5) -> list[list]:
    rows = []
    for i in range(n):
        open_ms = (start_s + i * 60) * 1000
        close_ms = open_ms + 59999
        o = base_px + i
        rows.append([open_ms, str(o), str(o + 10.0), str(o - 5.0), str(o + 2.0), str(vol), close_ms, str(vol * o), 50, str(tbv), str(tbv * o), "0"])
    return rows


def test_parse_binance_and_okx_1m_filters_forming_and_conflicts() -> None:
    base = 1798178400  # aligned 1H UTC
    now_ts = base + 3 * 60 + 15.0  # 3 full closed minutes; minute 3 is still forming

    b_raw = _bin_1m_raw(base, 4)
    # Add valid conflicting duplicate for minute 1
    dup = list(b_raw[1])
    dup[2] = "51200.0"
    dup[4] = "51111.0"
    b_raw.append(dup)
    b_parsed = intraday.parse_binance_1m(b_raw, now_ts)
    assert [r[0] for r in b_parsed] == [base, base + 120]

    o_raw = {
        "code": "0",
        "data": [
            [str((base + 180) * 1000), "50000", "50010", "49990", "50005", "10", "10", "500000", "0"],  # unconfirmed
            [str((base + 120) * 1000), "50000", "50010", "49990", "50005", "10", "10", "500000", "1"],
            [str((base + 60) * 1000), "50000", "50010", "49990", "50005", "10", "10", "500000", "1"],
            [str((base + 60) * 1000), "50000", "51000", "49990", "50999", "10", "10", "500000", "1"],  # conflict
            [str(base * 1000), "50000", "50010", "49990", "50005", "10", "10", "500000", "1"],
        ],
    }
    o_parsed = intraday.parse_okx_1m(o_raw, now_ts)
    assert [r[0] for r in o_parsed] == [base, base + 120]


def test_aggregate_1m_bars_drops_forming_and_partial_buckets() -> None:
    base = 1798178400  # aligned 15m/1h
    now_ts = base + 17 * 60 + 10.0  # [15m, 18m) is still forming
    rows = intraday.parse_binance_1m(_bin_1m_raw(base, 18), now_ts)
    # Remove minute 7 to create a partial 3m bucket [6m, 9m) and gappy 15m bucket [0m, 15m)
    rows_gap = [r for r in rows if r[0] != base + 7 * 60]

    b3, c3 = intraday.aggregate_1m_bars(rows_gap, 3, now_ts)
    # Complete 3m buckets: [0,3), [3,6), [9,12), [12,15) = 4; [6,9) dropped partial; [15,18) forming skipped
    assert len(b3) == 4 and c3[0] == "partial" and c3[3] == 1 and c3[4] == 1

    b15, c15 = intraday.aggregate_1m_bars(rows_gap, 15, now_ts)
    assert b15 == [] and c15[0] == "empty" and c15[3] == 1 and c15[4] == 1

    b15_full, c15_full = intraday.aggregate_1m_bars(rows, 15, now_ts)
    assert len(b15_full) == 1 and c15_full[0] == "complete" and c15_full[3] == 0


def test_ccam_and_eac_boundaries_and_60m_rule() -> None:
    close_1h = 1798182000  # aligned 1H UTC
    bars = []
    # Baseline [close-12m, close-6m)
    for i in range(6):
        bars.append([close_1h - (12 - i) * 60, 50000.0, 50010.0, 49990.0, 50000.0, 10.0, 500000.0, 5.0, 50])
    # Tail [close-6m, close) with sharp downside move + volume spike + taker sell pressure
    for i in range(6):
        px = 50000.0 - i * 100.0
        bars.append([close_1h - (6 - i) * 60, px, px + 5.0, px - 105.0, px - 100.0, 40.0, 2e6, 8.0, 200])

    ccam_rows, flagged = intraday.evaluate_ccam(bars, [("1h", 3600, 6), ("4h", 14400, 24)], now_ts=close_1h)
    by_tf = {r[0]: r for r in ccam_rows}
    assert by_tf["1h"][1] == "ANOMALY_FLAGGED" and by_tf["1h"][4] == 6 and by_tf["1h"][5] == 0
    assert by_tf["4h"][1] == "UNASSESSED" and by_tf["4h"][5] == 24

    # At close_1h + 30m -> PENDING (OBSERVATORY_ONLY)
    post_30 = bars + [[close_1h + i * 60, 49400.0, 49410.0, 49390.0, 49400.0, 10.0, 494000.0, 5.0, 50] for i in range(30)]
    eac_p = intraday.evaluate_eac(post_30, flagged, now_ts=close_1h + 30 * 60, horizon_min=60)
    assert eac_p[0] == "OBSERVATORY_ONLY" and eac_p[1] is True and eac_p[3][0][3] == "PENDING" and eac_p[3][0][5] == 30

    # At close_1h + 60m with all 60 bars holding lower -> RESOLVED / held
    post_60 = bars + [[close_1h + i * 60, 49350.0, 49360.0, 49340.0, 49350.0, 10.0, 493500.0, 5.0, 50] for i in range(60)]
    eac_r = intraday.evaluate_eac(post_60, flagged, now_ts=close_1h + 60 * 60, horizon_min=60)
    assert eac_r[0] == "RESOLVED" and eac_r[1] is False and eac_r[3][0][4] == "held"

    # Missing minute 0 inside post-close 60m -> UNRESOLVED_GAP without shifting start timestamp
    post_gap = [b for b in post_60 if b[0] != close_1h]
    eac_g = intraday.evaluate_eac(post_gap, flagged, now_ts=close_1h + 60 * 60, horizon_min=60)
    assert eac_g[0] == "OBSERVATORY_ONLY" and eac_g[3][0][3] == "UNRESOLVED_GAP" and eac_g[3][0][1] == close_1h

    # Missing tail minute -> CCAM UNASSESSED
    ccam_gap, fl_gap = intraday.evaluate_ccam(bars[:-1], [("1h", 3600, 6)], now_ts=close_1h)
    assert ccam_gap[0][1] == "UNASSESSED" and fl_gap == []


def test_merge_history_1m_prunes_48h() -> None:
    now_ts = 1798182000.0
    old_row = [int(now_ts) - 50 * 3600, 50000.0, 50010.0, 49990.0, 50000.0, 1.0, 50000.0, 0.5, 1]
    keep_row = [int(now_ts) - 2 * 3600, 50100.0, 50110.0, 50090.0, 50100.0, 2.0, 100200.0, 1.0, 2]
    fresh_row = [int(now_ts) - 120, 50200.0, 50210.0, 50190.0, 50200.0, 3.0, 150600.0, 1.5, 3]
    merged = intraday.merge_1m_rows([old_row, keep_row], [fresh_row], now_ts, keep_hours=48)
    assert [r[0] for r in merged] == [keep_row[0], fresh_row[0]]


def test_collectors_wave2_neutrality_and_schema(primary_bundle: dict) -> None:
    cfg = load_contract()
    base = 1798178400  # aligned 1H UTC
    now_ts = base + 30 * 60 + 20.0

    # Binance k1m (30 closed minutes)
    b_raw = dict(primary_bundle["binance_spot"])
    b_raw["k1m"] = _bin_1m_raw(base, 31)
    _, s_bin, ctx_bin = collect_binance_spot(now_ts, cfg, raw_override=b_raw)
    assert s_bin["spot_flow"]["spot_flow.binance.bars_1m_stored"]["value"] == 30
    assert s_bin["spot_flow"]["spot_flow.binance.intraday_15m_bar"]["status"] == "OK"
    assert s_bin["spot_flow"]["spot_flow.binance.ccam_summary"]["status"] == "OK"
    assert s_bin["spot_flow"]["spot_flow.binance.eac_summary"]["value"][0] == "NO_QUALIFYING_EVENT"
    assert len(ctx_bin["bars_1m_bin"]) == 30

    # OKX taker_5m + swap_1m + oi_5m
    end_5m = int(now_ts) // 300 * 300
    o_raw = dict(primary_bundle["okx_market"])
    o_raw["taker_5m"] = {"code": "0", "data": [[str((end_5m - 300) * 1000), "10.0", "15.0"]]}
    o_raw["oi_5m"] = {
        "code": "0",
        "data": [
            [str((end_5m - 300) * 1000), "100", "34100", "1705000000"],
            [str((end_5m - 4 * 300) * 1000), "100", "34000", "1700000000"],
        ],
    }
    o_raw["swap_1m"] = {
        "code": "0",
        "data": [
            [str((base + i * 60) * 1000), "50000", "50010", "49990", "50005", "10", "10", "500000", "1"]
            for i in range(30)
        ],
    }
    okx_ctx: dict = {}
    _, s_okx = collect_okx_market(now_ts, cfg, raw_override=o_raw, okx_ctx=okx_ctx)
    assert s_okx["derivs"]["derivs.okx.perp_cvd_5m_btc"]["value"] == 5.0
    assert s_okx["derivs"]["derivs.okx.swap_bars_1m_stored"]["value"] == 30
    assert len(okx_ctx["bars_1m_okx"]) == 30

    hist_out: dict = {}
    pkt = build_master_packet(
        binance_raw=b_raw,
        spot_venues_raw=primary_bundle["spot_venues"],
        okx_raw=o_raw,
        deribit_raw=primary_bundle["deribit_options"],
        network_raw=primary_bundle["bitcoin_network"],
        onchain_macro_raw=primary_bundle["onchain_macro"],
        news_raw={k: v.encode("utf-8") if isinstance(v, str) else None for k, v in primary_bundle["news_rss"].items()},
        now_ts=now_ts,
        history_1m_out=hist_out,
    )
    assert "derivs.matched_positioning_summary" in pkt["sections"]["derivs"]
    assert len(hist_out["binance_btcusdt_spot_1m"]) == 30
    assert len(hist_out["okx_btcusdt_swap_1m"]) == 30
    assert scan_packet_neutrality(pkt) == []
    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    jsonschema.validate(instance=pkt, schema=schema)
    assert not any(
        e for e in validate_packet(pkt) if "neutrality" in e or "duplicate" in e or "missing field" in e
    )
