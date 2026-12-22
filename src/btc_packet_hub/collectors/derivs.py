"""Direct derivatives & options collectors: OKX (Spot/Perp/OI/Funding/Multi-TF CVD) and Deribit."""

from __future__ import annotations

import math
from typing import Any

from btc_packet_hub.envelope import count_statuses, make_metric, make_spoke_health
from btc_packet_hub.fetcher import combine_digests, fetch_json_with_meta
from btc_packet_hub.indicators import book_bands, percentile_rank
from btc_packet_hub.timefmt import epoch_seconds, num_or_none


def _closed_okx_taker(raw: Any, now_ts: float, bar_sec: int) -> list[tuple[int, float, float]]:
    """Return oldest->newest closed bars [(open_ts, sell_btc, buy_btc)]."""
    rows = raw.get("data") if isinstance(raw, dict) else None
    if not isinstance(rows, list):
        return []
    out: list[tuple[int, float, float]] = []
    for r in rows:
        if not isinstance(r, list) or len(r) < 3:
            continue
        ts_s = int(int(r[0]) // 1000)
        if ts_s + bar_sec > int(now_ts):
            continue
        out.append((ts_s, float(r[1]), float(r[2])))
    out.sort(key=lambda x: x[0])
    return out


def _sum_perp_cvd(bars: list[tuple[int, float, float]], count: int) -> tuple[float | None, float | None]:
    if len(bars) < count or count <= 0:
        return None, None
    sub = bars[-count:]
    cvd = round(sum(buy - sell for _, sell, buy in sub), 2)
    return cvd, float(sub[-1][0])


def collect_okx_market(
    now_ts: float,
    cfg: dict[str, Any],
    *,
    raw_override: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, dict[str, dict[str, Any]]]]:
    src_cfg = cfg["sources"]["okx_market"]
    max_age_h = float(cfg["spoke_max_age_h"]["okx_market"])
    m_ages = cfg["metric_max_age_h"]
    skew_s = float(cfg.get("future_skew_s", 600.0))

    endpoints = {
        "spot_ticker": "https://www.okx.com/api/v5/market/ticker?instId=BTC-USDT",
        "spot_books": "https://www.okx.com/api/v5/market/books?instId=BTC-USDT&sz=400",
        "swap_ticker": "https://www.okx.com/api/v5/market/ticker?instId=BTC-USDT-SWAP",
        "oi": "https://www.okx.com/api/v5/public/open-interest?instType=SWAP&instId=BTC-USDT-SWAP",
        "oi_4h": "https://www.okx.com/api/v5/rubik/stat/contracts/open-interest-history?instId=BTC-USDT-SWAP&period=4H&limit=30",
        "funding": "https://www.okx.com/api/v5/public/funding-rate?instId=BTC-USDT-SWAP",
        "funding_hist": "https://www.okx.com/api/v5/public/funding-rate-history?instId=BTC-USDT-SWAP&limit=100",
        "taker_15m": "https://www.okx.com/api/v5/rubik/stat/taker-volume-contract?instId=BTC-USDT-SWAP&period=15m&unit=0&limit=32",
        "taker_1h": "https://www.okx.com/api/v5/rubik/stat/taker-volume-contract?instId=BTC-USDT-SWAP&period=1H&unit=0&limit=48",
        "taker_1d": "https://www.okx.com/api/v5/rubik/stat/taker-volume-contract?instId=BTC-USDT-SWAP&period=1D&unit=0&limit=35",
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

    def put(sec: str, key: str, val: Any, unit: str, up_path: str, epi: str, ts: float | None, cadence: str, scope: str) -> None:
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
            cadence=cadence,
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
    for bkey, btag in (("0.5", "0_5pct"), ("1.0", "1pct")):
        b = bands.get(bkey) or {}
        put("spot_flow", f"spot_flow.okx.l2_bid_{btag}_btc", b.get("bid_btc"), "BTC", f"books.band_{bkey}.bid_btc", "OBSERVED", bk_ts, "live_snapshot", "okx_btcusdt")
        put("spot_flow", f"spot_flow.okx.l2_ask_{btag}_btc", b.get("ask_btc"), "BTC", f"books.band_{bkey}.ask_btc", "OBSERVED", bk_ts, "live_snapshot", "okx_btcusdt")
        put("spot_flow", f"spot_flow.okx.l2_imb_{btag}_pct", b.get("imb_pct"), "pct", f"books.band_{bkey}.imb_pct", "DERIVED", bk_ts, "live_snapshot", "okx_btcusdt")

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
    if oi_usd is None and oi_btc is not None and perp_px is not None:
        oi_usd = oi_btc * perp_px
    oi_ts = epoch_seconds(oi_row.get("ts"), allow_ms=True) or sw_ts
    put("derivs", "derivs.okx.oi_btc", round(oi_btc, 2) if oi_btc is not None else None, "BTC", "open-interest.oiCcy", "OBSERVED", oi_ts, "live_snapshot", swap_scope)
    put("derivs", "derivs.okx.oi_usd", round(oi_usd, 2) if oi_usd is not None else None, "USD", "open-interest.oiUsd", "OBSERVED", oi_ts, "live_snapshot", swap_scope)

    # Closed 4H OI deltas
    oi4_rows = (raw.get("oi_4h") or {}).get("data") if isinstance(raw.get("oi_4h"), dict) else []
    oi4_closed: list[tuple[int, float]] = []
    for r in oi4_rows or []:
        if isinstance(r, list) and len(r) >= 3:
            ts_s = int(int(r[0]) // 1000)
            if ts_s + 14400 <= int(now_ts):
                oi4_closed.append((ts_s, float(r[2])))
    oi4_closed.sort(key=lambda x: x[0])
    oi4_ts = float(oi4_closed[-1][0]) if oi4_closed else None
    d4_btc = round(oi4_closed[-1][1] - oi4_closed[-2][1], 2) if len(oi4_closed) >= 2 else None
    d4_pct = round((d4_btc / oi4_closed[-2][1]) * 100.0, 3) if (d4_btc is not None and oi4_closed[-2][1] > 0) else None
    d24_btc = round(oi4_closed[-1][1] - oi4_closed[-7][1], 2) if len(oi4_closed) >= 7 else None
    d24_pct = round((d24_btc / oi4_closed[-7][1]) * 100.0, 3) if (d24_btc is not None and oi4_closed[-7][1] > 0) else None
    put("derivs", "derivs.okx.oi_4h_delta_btc", d4_btc, "BTC", "derived:oi_history(4h).delta_1", "DERIVED", oi4_ts, "closed_4h", swap_scope)
    put("derivs", "derivs.okx.oi_4h_delta_pct", d4_pct, "pct", "derived:oi_history(4h).delta_1_pct", "DERIVED", oi4_ts, "closed_4h", swap_scope)
    put("derivs", "derivs.okx.oi_24h_delta_btc", d24_btc, "BTC", "derived:oi_history(4h).delta_6", "DERIVED", oi4_ts, "closed_4h", swap_scope)
    put("derivs", "derivs.okx.oi_24h_delta_pct", d24_pct, "pct", "derived:oi_history(4h).delta_6_pct", "DERIVED", oi4_ts, "closed_4h", swap_scope)

    # Funding + 100-settlement (~33d) percentile
    fr_list = (raw.get("funding") or {}).get("data") if isinstance(raw.get("funding"), dict) else []
    fr_row = fr_list[0] if isinstance(fr_list, list) and fr_list else {}
    fr_raw = num_or_none(fr_row.get("fundingRate"))
    fr_pct = round(fr_raw * 100.0, 6) if fr_raw is not None else None
    fr_ts = epoch_seconds(fr_row.get("ts"), allow_ms=True) or sw_ts
    fr_hist = [
        float(r["fundingRate"]) * 100.0
        for r in ((raw.get("funding_hist") or {}).get("data") or [])
        if isinstance(r, dict) and r.get("fundingRate") is not None
    ]
    fr_pctl = percentile_rank(fr_hist, fr_pct) if (fr_pct is not None and len(fr_hist) >= 10) else None
    put("derivs", "derivs.okx.funding_8h_pct", fr_pct, "pct", "funding-rate.fundingRate*100", "OBSERVED", fr_ts, "live_snapshot", swap_scope)
    put("derivs", "derivs.okx.funding_8h_pctl", fr_pctl, "percentile_0_100", "derived:funding_history_pctl", "DERIVED", fr_ts, "live_snapshot", swap_scope)

    # Multi-TF Perp CVD (15m, 1h, 4h, 24h, 7d, 30d) in BTC (closed bars only!)
    t15 = _closed_okx_taker(raw.get("taker_15m"), now_ts, 900)
    t1h = _closed_okx_taker(raw.get("taker_1h"), now_ts, 3600)
    t1d = _closed_okx_taker(raw.get("taker_1d"), now_ts, 86400)

    cvd_15m, ts_15m = _sum_perp_cvd(t15, 1)
    cvd_1h_15, ts_1h_15 = _sum_perp_cvd(t15, 4)
    cvd_1h_1h, ts_1h_1h = _sum_perp_cvd(t1h, 1)
    cvd_4h, ts_4h = _sum_perp_cvd(t1h, 4)
    cvd_24h, ts_24h = _sum_perp_cvd(t1h, 24)
    cvd_7d, ts_7d = _sum_perp_cvd(t1d, 7)
    cvd_30d, ts_30d = _sum_perp_cvd(t1d, 30)

    put("derivs", "derivs.okx.perp_cvd_15m_btc", cvd_15m, "BTC", "derived:taker(15m).cvd_1bar", "DERIVED", ts_15m, "closed_15m", swap_scope)
    put("derivs", "derivs.okx.perp_cvd_1h_btc", cvd_1h_15 if cvd_1h_15 is not None else cvd_1h_1h, "BTC", "derived:taker(15m).cvd_4bar", "DERIVED", ts_1h_15 or ts_1h_1h, "closed_15m", swap_scope)
    put("derivs", "derivs.okx.perp_cvd_1h_1hbars_btc", cvd_1h_1h, "BTC", "derived:taker(1h).cvd_1bar", "DERIVED", ts_1h_1h, "closed_1h", swap_scope)
    put("derivs", "derivs.okx.perp_cvd_4h_btc", cvd_4h, "BTC", "derived:taker(1h).cvd_4bar", "DERIVED", ts_4h, "closed_1h", swap_scope)
    put("derivs", "derivs.okx.perp_cvd_24h_btc", cvd_24h, "BTC", "derived:taker(1h).cvd_24bar", "DERIVED", ts_24h, "closed_1h", swap_scope)
    put("derivs", "derivs.okx.perp_cvd_7d_btc", cvd_7d, "BTC", "derived:taker(1d).cvd_7bar", "DERIVED", ts_7d, "closed_1d", swap_scope)
    put("derivs", "derivs.okx.perp_cvd_30d_btc", cvd_30d, "BTC", "derived:taker(1d).cvd_30bar", "DERIVED", ts_30d, "closed_1d", swap_scope)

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
    start_ms = end_ms - 365 * 86400 * 1000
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

    def put(key: str, val: Any, unit: str, up_path: str, epi: str, ts: float | None, cadence: str, scope: str) -> None:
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
            cadence=cadence,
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
    dvol_series = [float(r[4]) for r in (dvol_data or []) if isinstance(r, list) and len(r) >= 5 and r[4] is not None]
    dvol_cur = round(dvol_series[-1], 2) if dvol_series else None
    dvol_pctl = percentile_rank(dvol_series, dvol_cur) if (dvol_cur is not None and len(dvol_series) >= 30) else None
    dvol_ts = epoch_seconds(dvol_data[-1][0], allow_ms=True) if (isinstance(dvol_data, list) and dvol_data) else p_ts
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
    for item in opt_rows or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("instrument_name") or "")
        oi_c = float(item.get("open_interest") or 0.0)
        parts = name.split("-")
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

    put("derivs.deribit.opt_total_oi_contracts", tot_oi, "contracts", "book_summary.sum_oi", "OBSERVED", opt_ts, "live_snapshot", opt_scope)
    put("derivs.deribit.opt_put_oi_contracts", round(put_oi, 1) if opt_rows else None, "contracts", "book_summary.put_oi", "OBSERVED", opt_ts, "live_snapshot", opt_scope)
    put("derivs.deribit.opt_call_oi_contracts", round(call_oi, 1) if opt_rows else None, "contracts", "book_summary.call_oi", "OBSERVED", opt_ts, "live_snapshot", opt_scope)
    put("derivs.deribit.opt_put_call_oi_ratio", pc_ratio, "ratio", "derived:put_oi/call_oi", "DERIVED", opt_ts, "live_snapshot", opt_scope)
    put("derivs.deribit.opt_atm_iv", atm_iv, "vol_pts", "book_summary.nearest_atm_mark_iv", "OBSERVED", opt_ts, "live_snapshot", opt_scope)
    put("derivs.deribit.opt_largest_expiry", largest_exp, "label_neutral", "book_summary.largest_oi_expiry", "OBSERVED", opt_ts, "live_snapshot", opt_scope)
    put("derivs.deribit.opt_largest_expiry_oi_contracts", largest_exp_oi, "contracts", "book_summary.largest_oi_contracts", "OBSERVED", opt_ts, "live_snapshot", opt_scope)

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
