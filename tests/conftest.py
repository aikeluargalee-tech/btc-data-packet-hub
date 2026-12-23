"""Shared synthetic primary-endpoint fixtures for standalone M1 tests."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
NOW_TS = 1797948000.0  # 2026-12-22 14:00:00 UTC / 2026-12-22 22:00:00 SGT


def make_primary_bundle(now_ts: float = NOW_TS) -> dict[str, Any]:
    now_i = int(now_ts)
    # Closed 15m bars (20 bars)
    k15m = []
    for i in range(20):
        o = now_i - (20 - i) * 900
        c = o + 899
        px = 45000.0 + i * 10.0
        k15m.append([o * 1000, str(px), str(px + 25.0), str(px - 20.0), str(px + 5.0), "100.0", c * 1000, "4500000", 100, "60.0"])
    # Add one forming 15m bar that MUST be excluded!
    k15m.append([now_i * 1000, "99999", "99999", "99999", "99999", "99999", (now_i + 899) * 1000, "0", 1, "99999"])

    # Closed 1h bars (730 bars)
    k1h = []
    base_1h = (now_i // 3600) * 3600 - 730 * 3600
    for i in range(730):
        o = base_1h + i * 3600
        c = o + 3599
        px = 45000.0 + (i % 20) * 20.0
        k1h.append([o * 1000, str(px), str(px + 40.0), str(px - 30.0), str(px + 10.0), "500.0", c * 1000, "22500000", 500, "275.0"])

    # Closed 4h bars (80 bars)
    k4h = []
    base_4h = (now_i // 14400) * 14400 - 80 * 14400
    for i in range(80):
        o = base_4h + i * 14400
        c = o + 14399
        px = 44800.0 + (i % 15) * 35.0
        k4h.append([o * 1000, str(px), str(px + 80.0), str(px - 60.0), str(px + 15.0), "2000.0", c * 1000, "90000000", 1200, "1050.0"])

    # Closed 1d bars (220 bars)
    k1d = []
    base_1d = (now_i // 86400) * 86400 - 220 * 86400
    for i in range(220):
        o = base_1d + i * 86400
        c = o + 86399
        px = 52000.0 - i * 30.0
        k1d.append([o * 1000, str(px), str(px + 250.0), str(px - 220.0), str(px - 10.0), "18000.0", c * 1000, "800000000", 9000, "9500.0"])

    depth = {
        "bids": [["45190.0", "25.0"], ["45000.0", "40.0"], ["44600.0", "80.0"]],
        "asks": [["45210.0", "20.0"], ["45400.0", "35.0"], ["45800.0", "70.0"]],
    }

    okx_t15 = [[str((now_i - (i + 1) * 900) * 1000), "300.0", "360.0"] for i in range(8)]
    # Add forming 15m OKX perp taker bar that MUST be excluded
    okx_t15.insert(0, [str(now_i * 1000), "0.0", "999999.0"])
    okx_t1h = [[str((base_1h + (729 - i) * 3600) * 1000), "1000.0", "1150.0"] for i in range(30)]
    venue_day = (now_i+28800)//86400*86400-28800-220*86400
    okx_t1d = [[str((venue_day + (219 - i) * 86400) * 1000), "25000.0", "24500.0"] for i in range(32)]

    cb_candles = [[base_1h + (729 - i) * 3600, 45000.0, 45100.0, 44900.0, 45020.0 + (i % 5), 100.0] for i in range(24)]

    dvol_rows = [[(base_1d + (i+180) * 86400) * 1000, 50.0, 52.0, 49.0, 55.0 + (i % 10)] for i in range(40)]

    cm_rows = []
    for i in range(32):
        day_s = base_1d + (219 - 31 + i) * 86400
        import datetime as _dt
        d_str = _dt.datetime.fromtimestamp(day_s, tz=_dt.timezone.utc).strftime("%Y-%m-%dT00:00:00.000000000Z")
        cm_rows.append({"time": d_str, "PriceUSD": str(45000.0 + i * 10), "CapMVRVCur": "0.95", "AdrActCnt": "610000", "IssTotUSD": "19000000"})

    sc_rows = [{"date": str(base_1d + (219 - 35 + i) * 86400), "totalCirculatingUSD": {"peggedUSD": 270e9 + i * 1e8}} for i in range(36)]

    yh_ts = [base_1d + (219 - 39 + i) * 86400 for i in range(40)]
    def yh(base_v: float) -> dict[str, Any]:
        return {"chart": {"result": [{"timestamp": yh_ts, "indicators": {"quote": [{"close": [base_v + (i % 5) * 0.2 for i in range(40)]}]}}]}}

    rss_ok = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<rss version="2.0"><channel><title>Fed</title>'
        '<item><title>Policy Notice</title><link>https://www.federalreserve.gov/newsevents/pressreleases/1.htm</link>'
        '<pubDate>Tue, 22 Dec 2026 12:00:00 +0000</pubDate></item>'
        '<item><title>Scheduled Future Maintenance</title><link>https://www.cloudflarestatus.com/incidents/1</link>'
        '<pubDate>Tue, 26 Jan 2027 07:00:00 +0000</pubDate></item>'
        '</channel></rss>'
    )

    return {
        "binance_spot": {
            "ticker": {"symbol": "BTCUSDT", "price": "45200.00"},
            "k15m": k15m,
            "k1h": k1h,
            "k4h": k4h,
            "k1d": k1d,
            "depth": depth,
        },
        "spot_venues": {
            "cb_ticker": {"price": "45180.00", "time": "2026-12-22T13:59:50Z"},
            "cb_candles": cb_candles,
            "kraken": {"result": {"XXBTZUSD": {"c": ["45190.0", "0.01"]}}},
        },
        "okx_market": {
            "spot_ticker": {"code": "0", "data": [{"instId": "BTC-USDT", "last": "45205.0", "ts": str(now_i * 1000)}]},
            "spot_books": {"code": "0", "data": [{
                "bids": [[p, q, "0", "1"] for p, q in depth["bids"]],
                "asks": [[p, q, "0", "1"] for p, q in depth["asks"]],
                "ts": str(now_i * 1000),
            }]},
            "swap_ticker": {"code": "0", "data": [{"instId": "BTC-USDT-SWAP", "last": "45198.0", "ts": str(now_i * 1000)}]},
            "oi": {"code": "0", "data": [{"oiCcy": "31500.0", "oiUsd": "1423737000.0", "ts": str(now_i * 1000)}]},
            "oi_4h": {"code": "0", "data": [[str((base_4h + (79 - i) * 14400) * 1000), "310000", str(31000.0 + i * 50), "1400000000"] for i in range(10)]},
            "funding": {"code": "0", "data": [{"fundingRate": "0.00005", "fundingTime": str((now_i//28800+1)*28800000), "nextFundingTime": str((now_i//28800+2)*28800000), "ts": str(now_i * 1000)}]},
            "funding_hist": {"code": "0", "data": [{"fundingRate": str(0.00001 * i)} for i in range(15)]},
            "taker_15m": {"code": "0", "data": okx_t15},
            "taker_1h": {"code": "0", "data": okx_t1h},
            "taker_1d": {"code": "0", "data": okx_t1d},
            "ls_ratio": {"code": "0", "data": [[str(base_1h * 1000), "2.15"]]},
        },
        "deribit_options": {
            "perp": {"result": {"last_price": 45210.0, "index_price": 45200.0, "open_interest": 700000000.0, "funding_8h": 0.00004, "timestamp": now_i * 1000}},
            "dvol": {"result": {"data": dvol_rows}},
            "options": {"result": [
                {"instrument_name": "BTC-25DEC26-45000-C", "open_interest": 1200.0, "mark_iv": 62.5},
                {"instrument_name": "BTC-25DEC26-45000-P", "open_interest": 900.0, "mark_iv": 64.0},
            ]},
        },
        "bitcoin_network": {
            "fees": {"fastestFee": 3, "halfHourFee": 2, "hourFee": 1, "economyFee": 1, "minimumFee": 1},
            "mempool": {"count": 42000, "vsize": 25000000, "total_fee": 5000000},
            "diff": {"progressPercent": 67.5, "difficultyChange": -3.2, "remainingBlocks": 650, "estimatedRetargetDate": (now_i + 300000) * 1000, "timeAvg": 610000},
            "hashrate": {"currentHashrate": 890e18},
            "mp_height": "981200",
            "mp_hash": "00000000000000000001abc",
            "bs_height": "981200",
            "bs_hash": "00000000000000000001abc",
        },
        "onchain_macro": {
            "coinmetrics": {"data": cm_rows},
            "stablecoins": sc_rows,
            "fear_greed": {"data": [{"value": "15", "timestamp": str(base_1d + 219 * 86400)}]},
            "yf_dxy": yh(106.1),
            "yf_tnx": yh(4.9),
            "yf_vix": yh(17.5),
            "yf_spx": yh(7300.0),
            "yf_gold": yh(3500.0),
            "fred_dfii10": "observation_date,DFII10\n2026-12-21,2.84\n",
            "fred_walcl": "observation_date,WALCL\n2026-12-16,6750000\n",
            "fred_tga": "observation_date,WTREGEN\n2026-12-16,850000\n",
            "fred_rrp": "observation_date,RRPONTSYD\n2026-12-21,0.5\n",
            "fred_hy": "observation_date,BAMLH0A0HYM2\n2026-12-21,3.65\n",
        },
        "news_rss": {
            "fed_press": rss_ok,
            "sec_press": rss_ok,
            "bitcoin_core": rss_ok,
            "bitcoin_optech": rss_ok,
            "cloudflare_status": rss_ok,
            "coindesk_rss": rss_ok,
        },
    }


FIXTURES_DIR.mkdir(parents=True, exist_ok=True)
(FIXTURES_DIR / "primary_bundle.json").write_text(json.dumps(make_primary_bundle(), indent=2) + "\n", encoding="utf-8")


@pytest.fixture
def primary_bundle() -> dict[str, Any]:
    return copy.deepcopy(make_primary_bundle())
