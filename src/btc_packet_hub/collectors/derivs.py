"""Direct derivatives & options collectors: OKX (Spot/Perp/OI/Funding/Multi-TF CVD) and Deribit."""

from __future__ import annotations

import calendar
import math
import time
from typing import Any

from btc_packet_hub import intraday
from btc_packet_hub.envelope import count_statuses, make_metric, make_spoke_health
from btc_packet_hub.fetcher import combine_digests, fetch_json_with_meta
from btc_packet_hub.indicators import book_bands, bs_25d_strikes, publish_depth, percentile_rank
from btc_packet_hub.timefmt import epoch_seconds, num_or_none


def _closed_okx_taker(raw: Any, now_ts: float, bar_sec: int) -> list[tuple[int, float, float]]:
    """Return oldest->newest closed bars [(open_ts, sell_btc, buy_btc)]."""
    rows = raw.get("data") if isinstance(raw, dict) else None
    if not isinstance(rows, list):
        return []
    table = {}
    for r in rows:
        if not isinstance(r, list) or len(r) < 3:
            continue
        ms, sell, buy = map(num_or_none,r[:3])
        if ms is None or ms % 1000 or ms/1000 + bar_sec > now_ts:
            continue
        t = int(ms/1000)
        values = (sell, buy)
        if None in values or min(values) < 0 or table.get(t,values) != values:
            table[t] = (None,None)
        else:
            table[t] = values
    return [(t,*v) for t,v in sorted(table.items())]


def _sum_perp_cvd(bars, count, step, now):
    # OKX 1D contract buckets open at 00:00 SGT.
    offset = 28800 if step == 86400 else 0
    end = (int(now)+offset)//step*step-offset
    table = {t:(sell,buy) for t,sell,buy in bars}
    slots = [table.get(t) for t in range(end-count*step,end,step)]
    if any(pair is not None and None in pair for pair in slots):
        return None, end, "invalid_or_conflicting_slot"
    if None in slots:
        return None, None, None
    return round(sum(buy-sell for sell,buy in slots),2), end, None


def collect_okx_market(
    now_ts: float,
    cfg: dict[str, Any],
    *,
    raw_override: dict[str, Any] | None = None,
    prior_okx_1m: list[list[Any]] | None = None,
    okx_ctx: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, dict[str, dict[str, Any]]]]:
    src_cfg = cfg["sources"]["okx_market"]
    max_age_h = float(cfg["spoke_max_age_h"]["okx_market"])
    m_ages = cfg["metric_max_age_h"]
    skew_s = float(cfg.get("future_skew_s", 600.0))

    endpoints = {
        "spot_ticker": "https://www.okx.com/api/v5/market/ticker?instId=BTC-USDT",
        "spot_books": "https://www.okx.com/api/v5/market/books-full?instId=BTC-USDT&sz=5000",
        "swap_ticker": "https://www.okx.com/api/v5/market/ticker?instId=BTC-USDT-SWAP",
        "oi": "https://www.okx.com/api/v5/public/open-interest?instType=SWAP&instId=BTC-USDT-SWAP",
        "oi_5m": "https://www.okx.com/api/v5/rubik/stat/contracts/open-interest-history?instId=BTC-USDT-SWAP&period=5m&limit=12",
        "oi_1h": "https://www.okx.com/api/v5/rubik/stat/contracts/open-interest-history?instId=BTC-USDT-SWAP&period=1H&limit=8",
        "oi_4h": "https://www.okx.com/api/v5/rubik/stat/contracts/open-interest-history?instId=BTC-USDT-SWAP&period=4H&limit=30",
        "funding": "https://www.okx.com/api/v5/public/funding-rate?instId=BTC-USDT-SWAP",
        "funding_hist": "https://www.okx.com/api/v5/public/funding-rate-history?instId=BTC-USDT-SWAP&limit=100",
        "taker_5m": "https://www.okx.com/api/v5/rubik/stat/taker-volume-contract?instId=BTC-USDT-SWAP&period=5m&unit=0&limit=24",
        "taker_15m": "https://www.okx.com/api/v5/rubik/stat/taker-volume-contract?instId=BTC-USDT-SWAP&period=15m&unit=0&limit=32",
        "taker_1h": "https://www.okx.com/api/v5/rubik/stat/taker-volume-contract?instId=BTC-USDT-SWAP&period=1H&unit=0&limit=48",
        "taker_1d": "https://www.okx.com/api/v5/rubik/stat/taker-volume-contract?instId=BTC-USDT-SWAP&period=1D&unit=0&limit=35",
        "swap_1m": "https://www.okx.com/api/v5/market/candles?instId=BTC-USDT-SWAP&bar=1m&limit=300",
        "ls_ratio": "https://www.okx.com/api/v5/rubik/stat/contracts/long-short-account-ratio?ccy=BTC&period=1H",
    }

    raw: dict[str, Any] = {}
    errors: list[str] = []
    digests: list[str | None] = []
    if raw_override is not None:
        raw = raw_override
    else:
        for k, url in endpoints.items():
            data, err, dig = fetch_json_with_meta(url)
            raw[k] = data
            if dig:
                digests.append(dig)
            if err:
                errors.append(f"{k}:{err}")

    sections: dict[str, dict[str, dict[str, Any]]] = {"spot_flow": {}, "derivs": {}}

    def put(sec: str, key: str, val: Any, unit: str, up_path: str, epi: str, ts: float | None, cadence: str, scope: str, **quality) -> None:
        sections[sec][key] = make_metric(
            value=val,
            unit=unit,
            source=f"okx_market:{up_path}",
            epistemic_class=epi,
            as_of_ts=ts,
            now_ts=now_ts,
            max_age_h=float(m_ages[cadence]),
            future_skew_s=skew_s,
            scope=scope,
            cadence=cadence, **quality,
        )

    # OKX Spot + L2
    sp_list = (raw.get("spot_ticker") or {}).get("data") if isinstance(raw.get("spot_ticker"), dict) else []
    sp_row = sp_list[0] if isinstance(sp_list, list) and sp_list else {}
    okx_spot = num_or_none(sp_row.get("last"))
    sp_ts = epoch_seconds(sp_row.get("ts"), allow_ms=True) or (now_ts if okx_spot else None)
    put("spot_flow", "spot_flow.okx.spot_usd", round(okx_spot, 2) if okx_spot else None, "USD", "ticker(BTC-USDT).last", "OBSERVED", sp_ts, "live_snapshot", "okx_btcusdt")

    bk_list = (raw.get("spot_books") or {}).get("data") if isinstance(raw.get("spot_books"), dict) else []
    bk_row = bk_list[0] if isinstance(bk_list, list) and bk_list else {}
    bands = book_bands(bk_row.get("bids"), bk_row.get("asks"), okx_spot)
    bk_ts = epoch_seconds(bk_row.get("ts"), allow_ms=True) or sp_ts
    publish_depth(put, "okx", bands, bk_ts, "okx_btcusdt")

    # OKX Perp ticker, OI, Funding
    sw_list = (raw.get("swap_ticker") or {}).get("data") if isinstance(raw.get("swap_ticker"), dict) else []
    sw_row = sw_list[0] if isinstance(sw_list, list) and sw_list else {}
    perp_px = num_or_none(sw_row.get("last"))
    sw_ts = epoch_seconds(sw_row.get("ts"), allow_ms=True) or (now_ts if perp_px else None)
    basis_pct = round(((perp_px / okx_spot) - 1.0) * 100.0, 4) if (perp_px and okx_spot and okx_spot > 0) else None
    swap_scope = "okx_btc_usdt_swap"
    put("derivs", "derivs.okx.perp_price_usd", round(perp_px, 2) if perp_px else None, "USD", "ticker(BTC-USDT-SWAP).last", "OBSERVED", sw_ts, "live_snapshot", swap_scope)
    put("derivs", "derivs.okx.basis_pct", basis_pct, "pct", "derived:okx_perp_vs_spot", "DERIVED", sw_ts, "live_snapshot", swap_scope)

    oi_list = (raw.get("oi") or {}).get("data") if isinstance(raw.get("oi"), dict) else []
    oi_row = oi_list[0] if isinstance(oi_list, list) and oi_list else {}
    oi_btc = num_or_none(oi_row.get("oiCcy"))
    oi_usd = num_or_none(oi_row.get("oiUsd"))
    calculated = oi_usd is None
    if oi_usd is None and oi_btc is not None and perp_px is not None:
        oi_usd = oi_btc * perp_px
    oi_ts = epoch_seconds(oi_row.get("ts"), allow_ms=True)
    put("derivs", "derivs.okx.oi_btc", round(oi_btc, 2) if oi_btc is not None else None, "BTC", "open-interest.oiCcy", "OBSERVED", oi_ts, "live_snapshot", swap_scope)
    put("derivs", "derivs.okx.oi_usd", round(oi_usd, 2) if oi_usd is not None else None, "USD", "derived:oiCcy*perp" if calculated else "open-interest.oiUsd", "DERIVED" if calculated else "OBSERVED", min(oi_ts,sw_ts) if calculated and oi_ts and sw_ts else oi_ts, "live_snapshot", swap_scope)

    # Closed 4H OI deltas (preserve USD when 4th column present)
    oi_endpoints: dict[str, dict[str, Any]] = {}
    oi4_rows = (raw.get("oi_4h") or {}).get("data") if isinstance(raw.get("oi_4h"), dict) else []
    table: dict[int, tuple[float, float | None] | None] = {}
    end = int(now_ts)//14400*14400
    for r in oi4_rows or []:
        if isinstance(r, list) and len(r) >= 3:
            ms, v = num_or_none(r[0]), num_or_none(r[2])
            u_v = num_or_none(r[3]) if len(r) >= 4 else None
            if ms is not None and not ms%14400000 and ms/1000 < end and v is not None:
                t = int(ms/1000)
                pair4 = (v, u_v)
                table[t] = pair4 if table.get(t, pair4) == pair4 else None
    oi4_closed: list[tuple[int, float, float | None]] = []
    for t in range(end-14400, end-8*14400, -14400):
        slot_v = table.get(t)
        if slot_v is None:
            break
        oi4_closed.insert(0, (t, slot_v[0], slot_v[1]))
    oi4_ts = end if oi4_closed else None
    d4_btc = round(oi4_closed[-1][1] - oi4_closed[-2][1], 3) if len(oi4_closed) >= 2 else None
    d4_usd = round(oi4_closed[-1][2] - oi4_closed[-2][2], 2) if (len(oi4_closed) >= 2 and oi4_closed[-1][2] is not None and oi4_closed[-2][2] is not None) else None
    d4_pct = round(((oi4_closed[-1][1] - oi4_closed[-2][1]) / oi4_closed[-2][1]) * 100.0, 3) if (len(oi4_closed) >= 2 and oi4_closed[-2][1] > 0) else None
    d24_btc = round(oi4_closed[-1][1] - oi4_closed[-7][1], 3) if len(oi4_closed) >= 7 else None
    d24_usd = round(oi4_closed[-1][2] - oi4_closed[-7][2], 2) if (len(oi4_closed) >= 7 and oi4_closed[-1][2] is not None and oi4_closed[-7][2] is not None) else None
    d24_pct = round(((oi4_closed[-1][1] - oi4_closed[-7][1]) / oi4_closed[-7][1]) * 100.0, 3) if (len(oi4_closed) >= 7 and oi4_closed[-7][1] > 0) else None
    if len(oi4_closed) >= 2:
        oi_endpoints["4h"] = {
            "start_ts": oi4_closed[-2][0] + 14400,
            "end_ts": oi4_closed[-1][0] + 14400,
            "oi_start_btc": round(oi4_closed[-2][1], 3),
            "oi_end_btc": round(oi4_closed[-1][1], 3),
            "oi_delta_btc": d4_btc,
            "oi_delta_usd": d4_usd,
            "oi_delta_pct": d4_pct,
            "oi_source": "okx:open-interest-history(4H)",
        }
    if len(oi4_closed) >= 7:
        oi_endpoints["24h"] = {
            "start_ts": oi4_closed[-7][0] + 14400,
            "end_ts": oi4_closed[-1][0] + 14400,
            "oi_start_btc": round(oi4_closed[-7][1], 3),
            "oi_end_btc": round(oi4_closed[-1][1], 3),
            "oi_delta_btc": d24_btc,
            "oi_delta_usd": d24_usd,
            "oi_delta_pct": d24_pct,
            "oi_source": "okx:open-interest-history(4H)",
        }
    put("derivs", "derivs.okx.oi_4h_delta_btc", d4_btc, "BTC", "derived:oi_history(4h).delta_1", "DERIVED", oi4_ts, "closed_4h", swap_scope)
    put("derivs", "derivs.okx.oi_4h_delta_pct", d4_pct, "pct", "derived:oi_history(4h).delta_1_pct", "DERIVED", oi4_ts, "closed_4h", swap_scope)
    put("derivs", "derivs.okx.oi_24h_delta_btc", d24_btc, "BTC", "derived:oi_history(4h).delta_6", "DERIVED", oi4_ts, "closed_4h", swap_scope)
    put("derivs", "derivs.okx.oi_24h_delta_pct", d24_pct, "pct", "derived:oi_history(4h).delta_6_pct", "DERIVED", oi4_ts, "closed_4h", swap_scope)

    # F4: Closed 5m (for exact 15m delta) and 1H OI deltas (no interpolation!)
    def _closed_oi_detail(raw_obj: Any, bar_sec: int, span_steps: int, src_label: str) -> dict[str, Any] | None:
        rows_i = (raw_obj or {}).get("data") if isinstance(raw_obj, dict) else []
        tbl: dict[int, tuple[float, float] | None] = {}
        end_i = int(now_ts) // bar_sec * bar_sec
        for r in rows_i or []:
            if isinstance(r, list) and len(r) >= 4:
                ms_i, b_v, u_v = num_or_none(r[0]), num_or_none(r[2]), num_or_none(r[3])
                if ms_i is not None and not ms_i % (bar_sec * 1000) and ms_i / 1000 < end_i and b_v is not None and u_v is not None:
                    t_i = int(ms_i / 1000)
                    pair = (b_v, u_v)
                    tbl[t_i] = pair if tbl.get(t_i, pair) == pair else None
        cur_t = end_i - bar_sec
        prv_t = end_i - (span_steps + 1) * bar_sec
        cur_p = tbl.get(cur_t)
        prv_p = tbl.get(prv_t)
        if cur_p is None or prv_p is None:
            return None
        db = round(cur_p[0] - prv_p[0], 3)
        du = round(cur_p[1] - prv_p[1], 2)
        dp = round(((cur_p[0] - prv_p[0]) / prv_p[0]) * 100.0, 3) if prv_p[0] > 0 else None
        return {
            "start_ts": prv_t + bar_sec,
            "end_ts": end_i,
            "oi_start_btc": round(prv_p[0], 3),
            "oi_end_btc": round(cur_p[0], 3),
            "oi_delta_btc": db,
            "oi_delta_usd": du,
            "oi_delta_pct": dp,
            "oi_source": src_label,
        }

    if raw.get("oi_5m") is not None:
        det15 = _closed_oi_detail(raw.get("oi_5m"), 300, 3, "okx:open-interest-history(5m)")
        if det15 is not None:
            oi_endpoints["15m"] = det15
        put("derivs", "derivs.okx.oi_15m_delta_btc", det15["oi_delta_btc"] if det15 else None, "BTC", "derived:oi_history(5m).delta_3", "DERIVED", det15["end_ts"] if det15 else None, "closed_15m", swap_scope)
        put("derivs", "derivs.okx.oi_15m_delta_usd", det15["oi_delta_usd"] if det15 else None, "USD", "derived:oi_history(5m).delta_3_usd", "DERIVED", det15["end_ts"] if det15 else None, "closed_15m", swap_scope)
        put("derivs", "derivs.okx.oi_15m_delta_pct", det15["oi_delta_pct"] if det15 else None, "pct", "derived:oi_history(5m).delta_3_pct", "DERIVED", det15["end_ts"] if det15 else None, "closed_15m", swap_scope)
    if raw.get("oi_1h") is not None:
        det1h = _closed_oi_detail(raw.get("oi_1h"), 3600, 1, "okx:open-interest-history(1H)")
        if det1h is not None:
            oi_endpoints["1h"] = det1h
        put("derivs", "derivs.okx.oi_1h_delta_btc", det1h["oi_delta_btc"] if det1h else None, "BTC", "derived:oi_history(1h).delta_1", "DERIVED", det1h["end_ts"] if det1h else None, "closed_1h", swap_scope)
        put("derivs", "derivs.okx.oi_1h_delta_usd", det1h["oi_delta_usd"] if det1h else None, "USD", "derived:oi_history(1h).delta_1_usd", "DERIVED", det1h["end_ts"] if det1h else None, "closed_1h", swap_scope)
        put("derivs", "derivs.okx.oi_1h_delta_pct", det1h["oi_delta_pct"] if det1h else None, "pct", "derived:oi_history(1h).delta_1_pct", "DERIVED", det1h["end_ts"] if det1h else None, "closed_1h", swap_scope)
    if okx_ctx is not None:
        okx_ctx["oi_endpoints"] = oi_endpoints

    # Funding + 100-settlement (~33d) percentile
    fr_list = (raw.get("funding") or {}).get("data") if isinstance(raw.get("funding"), dict) else []
    fr_row = fr_list[0] if isinstance(fr_list, list) and fr_list else {}
    fr_raw = num_or_none(fr_row.get("fundingRate"))
    fr_pct = round(fr_raw * 100.0, 6) if fr_raw is not None else None
    fr_ts = epoch_seconds(fr_row.get("ts"), allow_ms=True)
    funding = raw.get("funding_hist")
    slots, conflicts = {}, set()
    for row in (funding.get("data") or []) if isinstance(funding,dict) else []:
        if not isinstance(row,dict):
            continue
        ms = num_or_none(row.get("fundingTime"))
        rate = num_or_none(row.get("realizedRate"))
        if ms is not None and ms <= now_ts*1000:
            if slots.get(ms,rate) != rate:
                conflicts.add(ms)
            slots[ms] = None if ms in conflicts else rate
    last = int(now_ts)//28800*28800000
    fr_hist = []
    for i in range(100):
        rate = slots.get(last-i*28800000)
        if rate is None:
            break
        fr_hist.append(rate*100)
    put("derivs", "derivs.okx.funding_8h_history_count", len(fr_hist), "events",
        "derived:fundingTime.realizedRate.consecutive", "DERIVED", last/1000 if fr_hist else None,
        "closed_4h", swap_scope, notes=["100 consecutive settled 8h events required."])
    next_ms = num_or_none(fr_row.get("nextFundingTime"))
    current_ms = num_or_none(fr_row.get("fundingTime"))
    if not current_ms or not next_ms or next_ms-current_ms != 28800000:
        fr_pct = None
    fr_pctl = percentile_rank(fr_hist, fr_pct) if fr_pct is not None and len(fr_hist)==100 else None
    put("derivs", "derivs.okx.funding_8h_pct", fr_pct, "pct", "funding-rate.fundingRate*100", "OBSERVED", fr_ts, "live_snapshot", swap_scope, missing_reason="missing_rate_or_unverified_8h_interval",
        notes=["Upcoming 8h funding forecast (fundingRate)."])
    put("derivs", "derivs.okx.funding_8h_pctl", fr_pctl, "percentile_0_100", "derived:fundingRate_vs_realizedRate_pctl", "DERIVED", fr_ts, "live_snapshot", swap_scope,
        notes=["Upcoming forecast versus 100 consecutive settled 8h realizedRate values."],
        missing_reason=f"requires_8h_rate_and_100_events_found_{len(fr_hist)}",
        conflict_reason="conflicting_funding_slot" if any(last-i*28800000 in conflicts for i in range(100)) else None)

    # Multi-TF Perp CVD (15m, 1h, 4h, 24h, 7d, 30d) in BTC (closed bars only!)
    t15 = _closed_okx_taker(raw.get("taker_15m"), now_ts, 900)
    t1h = _closed_okx_taker(raw.get("taker_1h"), now_ts, 3600)
    t1d = _closed_okx_taker(raw.get("taker_1d"), now_ts, 86400)

    for tag, bars, count, step, cadence in (
        ("15m", t15, 1, 900, "closed_15m"), ("1h", t15, 4, 900, "closed_15m"),
        ("1h_1hbars", t1h, 1, 3600, "closed_1h"), ("4h", t1h, 4, 3600, "closed_1h"),
        ("24h", t1h, 24, 3600, "closed_1h"), ("7d", t1d, 7, 86400, "closed_1d"),
        ("30d", t1d, 30, 86400, "closed_1d")):
        value, ts, error = _sum_perp_cvd(bars,count,step,now_ts)
        source = f"derived:taker-volume-contract(BTC-USDT-SWAP,unit=0,{step}s).cvd_{count}bar"
        if tag == "1h" and value is None and not error:
            value, ts, error = _sum_perp_cvd(t1h,1,3600,now_ts)
            source = "derived:taker-volume-contract(BTC-USDT-SWAP,unit=0,1H).native_fallback"
            cadence = "closed_1h"
        put("derivs", f"derivs.okx.perp_cvd_{tag}_btc", value, "BTC", source, "DERIVED",
            ts, cadence, swap_scope, conflict_reason=error, missing_reason="incomplete_cvd_window",
            notes=["1D opens 00:00 SGT."] if step==86400 else [])


    # Wave 2: Closed 5m perp CVD & rolling 48h OKX BTC-USDT-SWAP 1m intraday summary
    if raw.get("taker_5m") is not None:
        t5 = _closed_okx_taker(raw.get("taker_5m"), now_ts, 300)
        v5, ts5, err5 = _sum_perp_cvd(t5, 1, 300, now_ts)
        put("derivs", "derivs.okx.perp_cvd_5m_btc", v5, "BTC", "derived:taker-volume-contract(BTC-USDT-SWAP,unit=0,300s).cvd_1bar", "DERIVED", ts5, "closed_5m", swap_scope, conflict_reason=err5, missing_reason="incomplete_cvd_window")

    if raw.get("swap_1m") is not None or prior_okx_1m:
        fresh_okx_1m = intraday.parse_okx_1m(raw.get("swap_1m"), now_ts)
        merged_okx_1m = intraday.merge_1m_rows(prior_okx_1m, fresh_okx_1m, now_ts, keep_hours=48)
        if okx_ctx is not None:
            okx_ctx["bars_1m_okx"] = merged_okx_1m
        o1_ts = float(merged_okx_1m[-1][0] + 60) if merged_okx_1m else None
        put("derivs", "derivs.okx.swap_bars_1m_stored", len(merged_okx_1m), "bars", "candles(BTC-USDT-SWAP,1m).stored_48h", "OBSERVED", o1_ts or now_ts, "closed_1m", swap_scope)
        o3m, _ = intraday.aggregate_1m_bars(merged_okx_1m, 3, now_ts)
        o5m, _ = intraday.aggregate_1m_bars(merged_okx_1m, 5, now_ts)
        o15m, _ = intraday.aggregate_1m_bars(merged_okx_1m, 15, now_ts)
        sum_rows = []
        for tag, o_rows, step_s in (("1m", merged_okx_1m, 60), ("3m", o3m, 180), ("5m", o5m, 300), ("15m", o15m, 900)):
            sr = intraday.latest_bar_row(o_rows, step_s, has_taker=False, has_trades=False)
            if sr is not None:
                sum_rows.append([tag, *sr])
        if sum_rows:
            put("derivs", "derivs.okx.swap_intraday_summary", sum_rows, "rows", "derived:candles(BTC-USDT-SWAP,1m).summary", "DERIVED", o1_ts or now_ts, "closed_1m", swap_scope,
                notes=["tf, open_ts, close_ts, o, h, l, c, vol_btc, quote_vol, taker_buy_btc, taker_sell_btc, signed_delta_btc, trades, ret_pct, range_pct, prev_close, open_to_close_pct; trades=null (OKX public candles omits trade counts); return_basis=prev_close_to_close"])

    ls_rows = (raw.get("ls_ratio") or {}).get("data") if isinstance(raw.get("ls_ratio"), dict) else []
    ls_top = ls_rows[0] if isinstance(ls_rows, list) and ls_rows else None
    ls_val = num_or_none(ls_top[1]) if isinstance(ls_top, list) and len(ls_top) >= 2 else None
    ls_ts = epoch_seconds(ls_top[0], allow_ms=True) if isinstance(ls_top, list) and ls_top else None
    put("derivs", "derivs.okx.long_short_account_ratio", ls_val, "ratio", "long-short-account-ratio[0]", "OBSERVED", ls_ts, "closed_1h", "okx_accounts")

    all_m = {**sections["spot_flow"], **sections["derivs"]}
    counts = count_statuses(all_m)
    if okx_spot is None and perp_px is None:
        status = "OFFLINE"
    elif errors:
        status = "DEGRADED"
    else:
        status = "OK"

    health = make_spoke_health(
        spoke_id="okx_market",
        name=src_cfg["name"],
        enabled=True,
        required=bool(src_cfg.get("required", True)),
        status=status,
        fetch_error="; ".join(errors) if errors else None,
        urls=src_cfg["urls"],
        upstream_schema_version="okx_v5",
        built_ts=now_ts if status != "OFFLINE" else None,
        now_ts=now_ts,
        max_age_h=max_age_h,
        upstream_complete=(status == "OK"),
        upstream_gaps=errors,
        payload_sha256=combine_digests(digests),
        metrics_counts=counts,
        reasons=errors,
    )
    return health, sections


def collect_deribit_options(
    now_ts: float,
    cfg: dict[str, Any],
    binance_ctx: dict[str, Any],
    *,
    raw_override: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    src_cfg = cfg["sources"]["deribit_options"]
    max_age_h = float(cfg["spoke_max_age_h"]["deribit_options"])
    m_ages = cfg["metric_max_age_h"]
    skew_s = float(cfg.get("future_skew_s", 600.0))

    end_ms = int(now_ts * 1000)
    start_ms = end_ms - 367 * 86400 * 1000
    endpoints = {
        "perp": "https://www.deribit.com/api/v2/public/ticker?instrument_name=BTC-PERPETUAL",
        "dvol": f"https://www.deribit.com/api/v2/public/get_volatility_index_data?currency=BTC&resolution=1D&start_timestamp={start_ms}&end_timestamp={end_ms}",
        "options": "https://www.deribit.com/api/v2/public/get_book_summary_by_currency?currency=BTC&kind=option",
    }

    raw: dict[str, Any] = {}
    errors: list[str] = []
    digests: list[str | None] = []
    if raw_override is not None:
        raw = raw_override
    else:
        for k, url in endpoints.items():
            data, err, dig = fetch_json_with_meta(url)
            raw[k] = data
            if dig:
                digests.append(dig)
            if err:
                errors.append(f"{k}:{err}")

    bucket: dict[str, dict[str, Any]] = {}

    def put(key: str, val: Any, unit: str, up_path: str, epi: str, ts: float | None, cadence: str, scope: str, **quality) -> None:
        bucket[key] = make_metric(
            value=val,
            unit=unit,
            source=f"deribit_options:{up_path}",
            epistemic_class=epi,
            as_of_ts=ts,
            now_ts=now_ts,
            max_age_h=float(m_ages[cadence]),
            future_skew_s=skew_s,
            scope=scope,
            cadence=cadence, **quality,
        )

    perp_res = (raw.get("perp") or {}).get("result") if isinstance(raw.get("perp"), dict) else {}
    p_px = num_or_none(perp_res.get("last_price") or perp_res.get("mark_price"))
    idx_px = num_or_none(perp_res.get("index_price"))
    p_oi_usd = num_or_none(perp_res.get("open_interest"))
    p_oi_btc = round(p_oi_usd / idx_px, 2) if (p_oi_usd is not None and idx_px and idx_px > 0) else None
    fr8 = num_or_none(perp_res.get("funding_8h"))
    fr8_pct = round(fr8 * 100.0, 6) if fr8 is not None else None
    basis_pct = round(((p_px / idx_px) - 1.0) * 100.0, 4) if (p_px and idx_px and idx_px > 0) else None
    p_ts = epoch_seconds(perp_res.get("timestamp"), allow_ms=True) or (now_ts if p_px else None)

    perp_scope = "deribit_btc_perpetual"
    put("derivs.deribit.perp_price_usd", round(p_px, 2) if p_px else None, "USD", "ticker.last_price", "OBSERVED", p_ts, "live_snapshot", perp_scope)
    put("derivs.deribit.oi_usd", round(p_oi_usd, 2) if p_oi_usd is not None else None, "USD", "ticker.open_interest", "OBSERVED", p_ts, "live_snapshot", perp_scope)
    put("derivs.deribit.oi_btc", p_oi_btc, "BTC", "derived:oi_usd/index", "DERIVED", p_ts, "live_snapshot", perp_scope)
    put("derivs.deribit.funding_8h_pct", fr8_pct, "pct", "ticker.funding_8h*100", "OBSERVED", p_ts, "live_snapshot", perp_scope)
    put("derivs.deribit.basis_pct", basis_pct, "pct", "derived:perp_vs_index", "DERIVED", p_ts, "live_snapshot", perp_scope)

    # DVOL + percentile + IV-RV spread
    dvol_data = ((raw.get("dvol") or {}).get("result") or {}).get("data") if isinstance(raw.get("dvol"), dict) else []
    end = int(now_ts)//86400*86400
    closed = {}
    for row in dvol_data or []:
        if isinstance(row,list) and len(row)>=5:
            ms, value = num_or_none(row[0]), num_or_none(row[4])
            if ms is not None and not ms%86400000 and ms/1000 < end:
                t = int(ms/1000)
                closed[t] = value if closed.get(t,value)==value else None
    dvol_series = []
    for i in range(1,366):
        value = closed.get(end-i*86400)
        if value is None:
            break
        dvol_series.append(value)
    dvol_cur = round(dvol_series[0], 2) if dvol_series else None
    dvol_pctl = percentile_rank(dvol_series,dvol_series[0]) if len(dvol_series)==365 else None
    dvol_ts = end if dvol_series else None
    put("derivs.deribit.dvol_days",len(dvol_series),"days","derived:dvol.consecutive",
        "DERIVED",dvol_ts,"closed_1d","deribit_btc_options")
    rv30 = binance_ctx.get("rv30_pct")
    iv_rv = round(dvol_cur - rv30, 2) if (dvol_cur is not None and rv30 is not None) else None

    opt_scope = "deribit_btc_options"
    put("derivs.deribit.opt_dvol", dvol_cur, "vol_pts", "get_volatility_index_data[-1][4]", "OBSERVED", dvol_ts, "closed_1d", opt_scope)
    put("derivs.deribit.opt_dvol_pctl_1y", dvol_pctl, "percentile_0_100", "derived:dvol_1y_pctl", "DERIVED", dvol_ts, "closed_1d", opt_scope)
    put("derivs.deribit.opt_iv_rv_spread_vol_pts", iv_rv, "vol_pts", "derived:dvol_minus_binance_rv30", "DERIVED", dvol_ts, "closed_1d", opt_scope)

    # Options chain summary (put/call OI, largest expiry, nearest ATM IV)
    opt_rows = (raw.get("options") or {}).get("result") if isinstance(raw.get("options"), dict) else []
    put_oi = call_oi = 0.0
    exp_oi: dict[str, float] = {}
    atm_iv_candidates: list[tuple[float, float]] = []
    contracts = {}
    invalid = repeats = 0
    conflicts = set()
    for item in opt_rows if isinstance(opt_rows,list) else []:
        if not isinstance(item,dict):
            invalid += 1
            continue
        name = str(item.get("instrument_name") or "")
        parts = name.split("-")
        oi_c = num_or_none(item.get("open_interest"))
        if (len(parts)!=4 or parts[0]!="BTC" or not parts[1] or parts[3] not in ("P","C")
                or (num_or_none(parts[2]) or 0)<=0 or oi_c is None or oi_c<0):
            invalid += 1
            continue
        if name in contracts:
            if contracts[name] != item:
                conflicts.add(name)
            else:
                repeats += 1
        contracts[name] = item
    sides = {name[-1] for name in contracts}
    complete = not invalid and not conflicts and sides == {"C","P"}
    put("derivs.deribit.option_coverage",
        [len(contracts),invalid,repeats,len(conflicts),sorted(sides),complete] if opt_rows else None,
        "rows","derived:book_summary.coverage","DERIVED", now_ts if opt_rows else None,
        "live_snapshot",opt_scope,notes=["Unique, invalid, repeats, conflicts, sides, returned rows usable. Exchange universe unverified."])
    opt_rows = list(contracts.values()) if complete else []
    for item in opt_rows:
        parts = item["instrument_name"].split("-")
        oi_c = float(item["open_interest"])
        if len(parts) >= 4:
            exp, strike_s, cp = parts[1], parts[2], parts[3]
            exp_oi[exp] = exp_oi.get(exp, 0.0) + oi_c
            if cp == "P":
                put_oi += oi_c
            elif cp == "C":
                call_oi += oi_c
            m_iv = num_or_none(item.get("mark_iv"))
            try:
                strike = float(strike_s)
            except ValueError:
                strike = 0.0
            if m_iv is not None and m_iv > 0 and idx_px and idx_px > 0 and strike > 0 and oi_c > 0:
                atm_iv_candidates.append((abs(math.log(strike / idx_px)), m_iv))

    tot_oi = round(put_oi + call_oi, 1) if opt_rows else None
    pc_ratio = round(put_oi / call_oi, 3) if (opt_rows and call_oi > 0) else None
    largest_exp = max(exp_oi.items(), key=lambda kv: kv[1])[0] if exp_oi else None
    largest_exp_oi = round(exp_oi[largest_exp], 1) if largest_exp else None
    atm_iv = round(min(atm_iv_candidates, key=lambda x: x[0])[1], 2) if atm_iv_candidates else None
    opt_ts = now_ts if opt_rows else None

    put("derivs.deribit.opt_total_oi_contracts", tot_oi, "contracts", "book_summary.sum_oi", "DERIVED", opt_ts, "live_snapshot", opt_scope)
    put("derivs.deribit.opt_put_oi_contracts", round(put_oi, 1) if opt_rows else None, "contracts", "book_summary.put_oi", "DERIVED", opt_ts, "live_snapshot", opt_scope)
    put("derivs.deribit.opt_call_oi_contracts", round(call_oi, 1) if opt_rows else None, "contracts", "book_summary.call_oi", "DERIVED", opt_ts, "live_snapshot", opt_scope)
    put("derivs.deribit.opt_put_call_oi_ratio", pc_ratio, "ratio", "derived:put_oi/call_oi", "DERIVED", opt_ts, "live_snapshot", opt_scope)
    put("derivs.deribit.opt_atm_iv", atm_iv, "vol_pts", "book_summary.nearest_atm_mark_iv", "DERIVED", opt_ts, "live_snapshot", opt_scope)
    put("derivs.deribit.opt_largest_expiry", largest_exp, "label_neutral", "book_summary.largest_oi_expiry", "DERIVED", opt_ts, "live_snapshot", opt_scope)
    put("derivs.deribit.opt_largest_expiry_oi_contracts", largest_exp_oi, "contracts", "book_summary.largest_oi_contracts", "DERIVED", opt_ts, "live_snapshot", opt_scope)
    if not complete:
        for key, env in bucket.items():
            if "book_summary." in env["source"] and not key.endswith("option_coverage"):
                env.update(value=None, status="CONFLICT" if conflicts else "MISSING",
                           reason="conflicting_contract" if conflicts else "incomplete_option_chain")
    elif opt_rows:
        # T4: Expiry-matched Deribit options (target >=7 DTE vs largest OI separated) + ~25d BS skew
        def _exp_ts(exp_s: str) -> int | None:
            try:
                return calendar.timegm(time.strptime(exp_s, "%d%b%y")) + 8 * 3600
            except ValueError:
                return None

        by_exp: dict[str, dict[str, Any]] = {}
        iv_by_exp: dict[str, list[tuple[float, float, float, str]]] = {}
        for item in opt_rows:
            parts = item["instrument_name"].split("-")
            exp, strike_s, cp = parts[1], parts[2], parts[3]
            oi_c = float(item["open_interest"])
            strike = float(strike_s)
            rec = by_exp.setdefault(exp, {"call_oi": 0.0, "put_oi": 0.0, "strikes": {}})
            cs, ps = rec["strikes"].get(strike, (0.0, 0.0))
            if cp == "C":
                rec["call_oi"] += oi_c
                rec["strikes"][strike] = (cs + oi_c, ps)
            else:
                rec["put_oi"] += oi_c
                rec["strikes"][strike] = (cs, ps + oi_c)
            m_iv = num_or_none(item.get("mark_iv"))
            if m_iv is not None and m_iv > 0:
                iv_by_exp.setdefault(exp, []).append((strike, m_iv, oi_c, cp))

        ref_opt_ts = p_ts if p_ts is not None else now_ts
        exps_sorted = sorted((e for e in by_exp if _exp_ts(e) is not None), key=lambda e: _exp_ts(e) or 0)
        near_ex = next((e for e in exps_sorted if ((_exp_ts(e) or 0) - ref_opt_ts) / 86400.0 >= 7.0), exps_sorted[-1] if exps_sorted else None)
        reasons_map: dict[str, list[str]] = {}
        if near_ex:
            reasons_map.setdefault(near_ex, []).append("target_7dte")
        if largest_exp:
            reasons_map.setdefault(largest_exp, []).append("largest_oi")
        top30 = sorted(
            ((e, by_exp[e]["call_oi"] + by_exp[e]["put_oi"]) for e in exps_sorted if 0.0 < ((_exp_ts(e) or 0) - ref_opt_ts) / 86400.0 <= 30.5),
            key=lambda kv: -kv[1],
        )[:3]
        for e, _ in top30:
            reasons_map.setdefault(e, []).append("upcoming_top_oi")

        per_exp_rows: list[list[Any]] = []
        near_mp = near_pc = near_atm = near_dte = None
        for e in sorted(reasons_map, key=lambda ex: _exp_ts(ex) or 0):
            ets = _exp_ts(e)
            if ets is None:
                continue
            dte_v = round((ets - ref_opt_ts) / 86400.0, 1)
            rec = by_exp[e]
            c_oi, p_oi = rec["call_oi"], rec["put_oi"]
            pc_v = round(p_oi / c_oi, 3) if c_oi > 0 else None
            strikes = sorted(rec["strikes"])
            mp_v = None
            if strikes:
                best_pay = None
                for settle in strikes:
                    pay = sum((settle - k) * co for k, (co, _) in rec["strikes"].items() if settle > k and co > 0)
                    pay += sum((k - settle) * po for k, (_, po) in rec["strikes"].items() if settle < k and po > 0)
                    if best_pay is None or pay < best_pay:
                        best_pay = pay
                        mp_v = round(settle, 2)
            atm_v = None
            if idx_px and iv_by_exp.get(e):
                atm_v = round(min(iv_by_exp[e], key=lambda x: abs(x[0] - idx_px))[1], 2)
            per_exp_rows.append([e, ets, dte_v, reasons_map[e], round(c_oi, 1), round(p_oi, 1), round(c_oi + p_oi, 1), pc_v, mp_v, atm_v])
            if e == near_ex:
                near_mp, near_pc, near_atm, near_dte = mp_v, pc_v, atm_v, dte_v

        put("derivs.deribit.opt_per_expiry_summary", per_exp_rows, "rows", "derived:book_summary.per_expiry", "DERIVED", opt_ts, "live_snapshot", opt_scope,
            notes=["expiry, expiry_ts, dte, selection_reasons, call_oi, put_oi, total_oi, pc_ratio, max_pain_usd, atm_iv_pct"])
        put("derivs.deribit.opt_target_7dte_expiry", near_ex, "label_neutral", "derived:book_summary.target_7dte", "DERIVED", opt_ts, "live_snapshot", opt_scope)
        put("derivs.deribit.opt_target_7dte_max_pain_usd", near_mp, "USD", "derived:book_summary.target_max_pain", "DERIVED", opt_ts, "live_snapshot", opt_scope)
        put("derivs.deribit.opt_target_7dte_pc_ratio", near_pc, "ratio", "derived:book_summary.target_pc_ratio", "DERIVED", opt_ts, "live_snapshot", opt_scope)
        put("derivs.deribit.opt_target_7dte_atm_iv", near_atm, "vol_pts", "derived:book_summary.target_atm_iv", "DERIVED", opt_ts, "live_snapshot", opt_scope)

        # ~25-delta BS wing skew on target >=7 DTE expiry
        if near_ex and idx_px and near_atm and near_dte:
            pt, ct = bs_25d_strikes(idx_px, near_atm, near_dte)
            method = "approx_25d_bs"
            if pt is None or ct is None:
                pt, ct, method = idx_px * 0.85, idx_px * 1.15, "fixed_15pct_fallback"
            p_pool = [x for x in iv_by_exp.get(near_ex, []) if x[3] == "P" and x[2] > 0] or [x for x in iv_by_exp.get(near_ex, []) if x[3] == "P"]
            c_pool = [x for x in iv_by_exp.get(near_ex, []) if x[3] == "C" and x[2] > 0] or [x for x in iv_by_exp.get(near_ex, []) if x[3] == "C"]
            if p_pool and c_pool:
                pw = min(p_pool, key=lambda x: abs(x[0] - pt))
                cw = min(c_pool, key=lambda x: abs(x[0] - ct))
                put("derivs.deribit.opt_25d_wing_skew_vol_pts", round(pw[1] - cw[1], 2), "vol_pts", "derived:book_summary.skew_25d", "DERIVED", opt_ts, "live_snapshot", opt_scope)
                put("derivs.deribit.opt_25d_skew_detail", [round(pw[0], 2), round(pw[1], 2), round(pw[2], 1), round(cw[0], 2), round(cw[1], 2), round(cw[2], 1), method], "rows", "derived:book_summary.skew_detail", "DERIVED", opt_ts, "live_snapshot", opt_scope,
                    notes=["put_strike, put_iv, put_oi, call_strike, call_iv, call_oi, method"])


    counts = count_statuses(bucket)
    if p_px is None and dvol_cur is None and tot_oi is None:
        status = "OFFLINE"
    elif errors:
        status = "DEGRADED"
    else:
        status = "OK"

    health = make_spoke_health(
        spoke_id="deribit_options",
        name=src_cfg["name"],
        enabled=True,
        required=bool(src_cfg.get("required", True)),
        status=status,
        fetch_error="; ".join(errors) if errors else None,
        urls=src_cfg["urls"],
        upstream_schema_version="deribit_v2",
        built_ts=now_ts if status != "OFFLINE" else None,
        now_ts=now_ts,
        max_age_h=max_age_h,
        upstream_complete=(status == "OK"),
        upstream_gaps=errors,
        payload_sha256=combine_digests(digests),
        metrics_counts=counts,
        reasons=errors,
    )
    return health, bucket
