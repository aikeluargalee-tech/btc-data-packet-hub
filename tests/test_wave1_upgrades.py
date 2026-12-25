"""Tests for M1 Wave 1 upgrades (T1, B5, F1, F11 peg canary, F4 5m/1H OI, T4 options, B4 FRED CSV)."""

from __future__ import annotations

import json
import pathlib

from btc_packet_hub.collectors.derivs import collect_deribit_options, collect_okx_market
from btc_packet_hub.collectors.onchain_macro import collect_onchain_macro
from btc_packet_hub.collectors.spot import collect_spot_venues
from btc_packet_hub.indicators import (
    KlineBar,
    bs_25d_strikes,
    detect_divergences,
    macd,
    rsi_series,
    stored_window_drawdown,
    synthesize_weekly_bars,
)
from btc_packet_hub.neutrality import scan_packet_neutrality

CFG_PATH = pathlib.Path(__file__).resolve().parent.parent / "config" / "contract_v1.json"


def _cfg() -> dict:
    return json.loads(CFG_PATH.read_text(encoding="utf-8"))


def test_t1_macd_weekly_divergences_and_b5_drawdown() -> None:
    # 200 closed daily bars aligned on UTC midnight
    start = 1780012800 - (1780012800 % 86400)
    bars = [
        KlineBar(
            open_ts=start + i * 86400,
            close_ts=start + (i + 1) * 86400 - 1,
            open=50000.0 + i * 10.0,
            high=50500.0 + i * 10.0 + (2000.0 if i == 100 else 0.0),
            low=49500.0 + i * 10.0 - (3000.0 if i == 150 else 0.0),
            close=50050.0 + i * 10.0,
            volume=1000.0,
            taker_buy_base=520.0,
        )
        for i in range(200)
    ]
    closes = [b.close for b in bars]
    m = macd(closes, 12, 26, 9)
    assert m is not None and len(m[3]) == 200
    rs = rsi_series(closes, 14)
    assert rs[13] is None and rs[14] is not None

    weekly = synthesize_weekly_bars(bars, now_ts=start + 201 * 86400)
    assert len(weekly) >= 27

    dd = stored_window_drawdown(bars)
    assert dd is not None and dd[0] == 200 and dd[2] > dd[5]

    div_bars = [KlineBar(i * 86400, (i + 1) * 86400 - 1, 100, 102, 99, 100, 10, 5) for i in range(15)]
    osc = [50.0] * 15
    div_bars[4] = KlineBar(4 * 86400, 5 * 86400 - 1, 95, 96, 80, 85, 10, 5)
    osc[4] = 25.0
    div_bars[10] = KlineBar(10 * 86400, 11 * 86400 - 1, 90, 92, 75, 82, 10, 5)
    osc[10] = 35.0
    divs = detect_divergences(div_bars, osc, 86400, "rsi14", left=2, right=2)
    assert any(r[0] == "pos_regular" and r[4] == 13 * 86400 for r in divs)


def test_f4_okx_5m_and_1h_oi_deltas() -> None:
    now_ts = 1798180000.0
    end_5m = int(now_ts) // 300 * 300
    end_1h = int(now_ts) // 3600 * 3600
    raw = {
        "oi_5m": {
            "data": [
                [str(end_5m * 1000), "100", "35000", "1750000000"],  # forming -> ignored
                [str((end_5m - 300) * 1000), "100", "34100", "1705000000"],
                [str((end_5m - 4 * 300) * 1000), "100", "34000", "1700000000"],
            ]
        },
        "oi_1h": {
            "data": [
                [str(end_1h * 1000), "100", "35000", "1750000000"],  # forming -> ignored
                [str((end_1h - 3600) * 1000), "100", "34250", "1712500000"],
                [str((end_1h - 2 * 3600) * 1000), "100", "34000", "1700000000"],
            ]
        },
    }
    _, sections = collect_okx_market(now_ts, _cfg(), raw_override=raw)
    d = sections["derivs"]
    assert d["derivs.okx.oi_15m_delta_btc"]["value"] == 100.0
    assert d["derivs.okx.oi_15m_delta_usd"]["value"] == 5000000.0
    assert d["derivs.okx.oi_1h_delta_btc"]["value"] == 250.0
    assert d["derivs.okx.oi_1h_delta_usd"]["value"] == 12500000.0


def test_t4_deribit_per_expiry_and_25d_skew() -> None:
    now_ts = 1798180000.0  # 2026-12-25 ~06:26 UTC
    put_k, call_k = bs_25d_strikes(49000.0, 55.0, 7.1)
    assert put_k is not None and call_k is not None and put_k < 49000.0 < call_k
    raw = {
        "perp": {"result": {"last_price": 49000.0, "index_price": 49000.0, "open_interest": 1e8, "funding_8h": 0.0001, "timestamp": int(now_ts * 1000)}},
        "options": {
            "result": [
                {"instrument_name": "BTC-25DEC26-48000-C", "open_interest": 1000.0, "mark_iv": 60.0},
                {"instrument_name": "BTC-25DEC26-48000-P", "open_interest": 2000.0, "mark_iv": 64.0},
                {"instrument_name": "BTC-1JAN27-46000-C", "open_interest": 300.0, "mark_iv": 54.0},
                {"instrument_name": "BTC-1JAN27-46000-P", "open_interest": 600.0, "mark_iv": 59.0},
                {"instrument_name": "BTC-1JAN27-49000-C", "open_interest": 200.0, "mark_iv": 55.0},
                {"instrument_name": "BTC-1JAN27-52000-C", "open_interest": 200.0, "mark_iv": 53.0},
            ]
        },
    }
    _, bucket = collect_deribit_options(now_ts, _cfg(), {"rv30_pct": 60.0}, raw_override=raw)
    assert bucket["derivs.deribit.opt_largest_expiry"]["value"] == "25DEC26"
    assert bucket["derivs.deribit.opt_target_7dte_expiry"]["value"] == "1JAN27"
    assert bucket["derivs.deribit.opt_target_7dte_max_pain_usd"]["value"] == 46000.0
    assert bucket["derivs.deribit.opt_25d_wing_skew_vol_pts"]["value"] == 6.0
    assert len(bucket["derivs.deribit.opt_per_expiry_summary"]["value"]) == 2
    assert scan_packet_neutrality({"sections": {"derivs": bucket}}) == []


def test_f11_usdt_peg_canary_and_warning() -> None:
    now_ts = 1798180000.0
    raw_ok = {
        "cb_ticker": {"price": "49700.0", "time": "2026-12-25T06:26:00Z"},
        "kraken": {"result": {"XXBTZUSD": {"c": ["49705.0"]}}},
        "cb_usdt": {"price": "0.9994"},
        "kr_usdt": {"result": {"USDTZUSD": {"c": ["0.9993"]}}},
    }
    _, b_ok = collect_spot_venues(now_ts, _cfg(), {"live_px": 49710.0, "bars_1h": []}, raw_override=raw_ok)
    assert b_ok["spot_flow.stable_peg.usdt_status"]["value"] == "OK"
    assert b_ok["spot_flow.coinbase.usdt_usd_dev_bps"]["value"] == -6.0

    raw_warn = dict(raw_ok, cb_usdt={"price": "0.9950"})
    _, b_warn = collect_spot_venues(now_ts, _cfg(), {"live_px": 49710.0, "bars_1h": []}, raw_override=raw_warn)
    assert b_warn["spot_flow.stable_peg.usdt_status"]["value"] == "DEPEG_WARNING"
    assert scan_packet_neutrality({"sections": {"spot_flow": b_ok}}) == []


def test_b4_fred_monthly_inflation_and_neutrality() -> None:
    now_ts = 1798180000.0
    # 15 monthly observations (index 100 -> 104.0 -> 105.04)
    lines = ["observation_date,CPIAUCSL"]
    vals = [100.0, 100.5, 101.0, 101.2, 101.5, 101.8, 102.0, 102.2, 102.4, 102.6, 102.8, 103.0, 103.5, 104.0, 105.04]
    dates = [
        "2025-09-01", "2025-10-01", "2025-11-01", "2025-12-01",
        "2026-01-01", "2026-02-01", "2026-03-01", "2026-04-01",
        "2026-05-01", "2026-06-01", "2026-07-01", "2026-08-01",
        "2026-09-01", "2026-10-01", "2026-11-01",
    ]
    for d, v in zip(dates, vals):
        lines.append(f"{d},{v}")
    raw = {
        "fred_cpi": ("\n".join(lines) + "\n").encode("utf-8"),
        "fred_fed_lo": b"observation_date,DFEDTARL\n2026-12-24,4.00\n",
        "fred_fed_hi": b"observation_date,DFEDTARU\n2026-12-24,4.25\n",
        "fred_ecbdfr": b"observation_date,ECBDFR\n2026-12-24,2.50\n",
    }
    _, sections = collect_onchain_macro(now_ts, _cfg(), {}, raw_override=raw)
    mc = sections["macro"]
    assert mc["macro.fred.fed_target_lower_pct"]["value"] == 4.0
    assert mc["macro.fred.fed_target_upper_pct"]["value"] == 4.25
    assert mc["macro.fred.ecb_dfr_pct"]["value"] == 2.5
    assert mc["macro.fred.cpi_mom_pct"]["value"] == 1.0
    assert mc["macro.fred.cpi_yoy_pct"]["value"] == 4.0
    assert mc["macro.fred.cpi_yoy_pct"]["status"] == "OK"
    assert scan_packet_neutrality({"sections": {"macro": mc}}) == []
