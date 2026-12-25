"""Closed 1m/3m/5m/15m intraday aggregation, crash evidence, CCAM (6/24/144m), and EAC (60m).

Pure Python 3 stdlib. Strictly closed UTC bars, conflict quarantine, zero fabricated data,
and neutral terminology compatible with M1's neutrality scanner.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Sequence

from btc_packet_hub.fetcher import read_json_file
from btc_packet_hub.indicators import KlineBar, wilder_atr
from btc_packet_hub.timefmt import num_or_none, to_iso_sgt, to_iso_utc

HISTORY_COLUMNS: list[str] = [
    "open_ts",
    "open",
    "high",
    "low",
    "close",
    "vol_btc",
    "quote_vol",
    "taker_buy_base",
    "trades",
]


def _r(val: Any, dp: int = 2) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        fv = float(val)
    except (TypeError, ValueError):
        return None
    return round(fv, dp) if math.isfinite(fv) else None


def _valid_1m_row(row: Any) -> list[Any] | None:
    if not isinstance(row, (list, tuple)) or len(row) < 8:
        return None
    try:
        ts = int(row[0])
        o, h, l, c = float(row[1]), float(row[2]), float(row[3]), float(row[4])
        v, qv, tbv = float(row[5]), float(row[6]), float(row[7])
        tr = int(row[8]) if len(row) >= 9 and row[8] is not None else None
    except (TypeError, ValueError, OverflowError):
        return None
    if ts < 0 or ts % 60 != 0 or (tr is not None and tr < 0):
        return None
    if not (0.01 <= l <= min(o, c) <= max(o, c) <= h <= 1e8):
        return None
    if not all(math.isfinite(x) and x >= 0.0 for x in (v, qv, tbv)):
        return None
    if tbv > v + 1e-8 and v >= 0.0:
        return None
    return [ts, o, h, l, c, v, qv, tbv, tr]


def parse_binance_1m(raw: Any, now_ts: float) -> list[list[Any]]:
    """Parse Binance Vision 1m klines strictly closed (close_ms <= now_ts*1000), dedup & quarantine conflicts."""
    if not isinstance(raw, list):
        return []
    now_ms = float(now_ts) * 1000.0
    slots: dict[int, list[Any]] = {}
    conflicts: set[int] = set()
    for row in raw:
        if not isinstance(row, (list, tuple)) or len(row) < 10:
            continue
        try:
            open_ms = int(row[0])
            close_ms = int(row[6])
            if open_ms < 0 or open_ms % 60000 != 0:
                continue
            if close_ms > now_ms:
                continue  # strictly exclude forming 1m candle
            ts = open_ms // 1000
            parsed = _valid_1m_row([
                ts,
                float(row[1]), float(row[2]), float(row[3]), float(row[4]),
                float(row[5]), float(row[7]), float(row[9]), int(row[8]),
            ])
        except (TypeError, ValueError, OverflowError):
            continue
        if parsed is None:
            continue
        if ts in conflicts:
            continue
        if ts in slots:
            if slots[ts] != parsed:
                conflicts.add(ts)
                slots.pop(ts, None)
            continue
        slots[ts] = parsed
    return [slots[t] for t in sorted(slots)]


def parse_okx_1m(raw: Any, now_ts: float) -> list[list[Any]]:
    """Parse OKX BTC-USDT-SWAP 1m candles strictly confirmed (c[8]=='1') and closed."""
    data = raw.get("data") if isinstance(raw, dict) else None
    if not isinstance(data, list):
        return []
    slots: dict[int, list[Any]] = {}
    conflicts: set[int] = set()
    for c in data:
        if not isinstance(c, (list, tuple)) or len(c) < 6:
            continue
        if len(c) >= 9 and str(c[8]) != "1":
            continue
        try:
            ms = int(c[0])
            if ms < 0 or ms % 60000 != 0:
                continue
            ts = ms // 1000
            if ts + 60 > float(now_ts):
                continue
            vol_btc = float(c[6]) if len(c) > 6 else float(c[5])
            qv = float(c[7]) if len(c) > 7 else 0.0
            parsed = _valid_1m_row([ts, float(c[1]), float(c[2]), float(c[3]), float(c[4]), vol_btc, qv, 0.0, None])
        except (TypeError, ValueError, OverflowError):
            continue
        if parsed is None:
            continue
        if ts in conflicts:
            continue
        if ts in slots:
            if slots[ts] != parsed:
                conflicts.add(ts)
                slots.pop(ts, None)
            continue
        slots[ts] = parsed
    return [slots[t] for t in sorted(slots)]


def _valid_eac_event(ev: Any) -> dict[str, Any] | None:
    if not isinstance(ev, dict):
        return None
    tf = ev.get("timeframe")
    ts = ev.get("anchor_close_ts")
    px = ev.get("anchor_close_price")
    tret = ev.get("tail_return_pct")
    if not isinstance(tf, str) or not tf.strip():
        return None
    try:
        ts_i = int(ts)
        px_f = float(px)
        tret_f = float(tret)
    except (TypeError, ValueError, OverflowError):
        return None
    if ts_i < 0 or not math.isfinite(px_f) or px_f <= 0 or not math.isfinite(tret_f):
        return None
    anoms = [str(a) for a in (ev.get("anomalies") or []) if isinstance(a, str) and a.strip()]
    return {
        "timeframe": tf.strip(),
        "anchor_close_ts": ts_i,
        "anchor_close_price": px_f,
        "tail_return_pct": tret_f,
        "anomalies": anoms,
    }


def load_history_1m(path: Path | None) -> dict[str, Any]:
    empty: dict[str, Any] = {
        "binance_btcusdt_spot_1m": [],
        "okx_btcusdt_swap_1m": [],
        "eac_events": [],
    }
    if path is None or not path.exists():
        return empty
    data, _ = read_json_file(path)
    if not isinstance(data, dict):
        return empty
    out: dict[str, Any] = {}
    for key in ("binance_btcusdt_spot_1m", "okx_btcusdt_swap_1m"):
        rows = data.get(key)
        cleaned: list[list[Any]] = []
        if isinstance(rows, list):
            for r in rows:
                v = _valid_1m_row(r)
                if v is not None:
                    if key == "okx_btcusdt_swap_1m":
                        v[8] = None  # normalize any legacy 0 trade counts from pre-F2 archives
                    cleaned.append(v)
        out[key] = cleaned
    eac_clean: list[dict[str, Any]] = []
    if isinstance(data.get("eac_events"), list):
        for ev in data["eac_events"]:
            ve = _valid_eac_event(ev)
            if ve is not None:
                eac_clean.append(ve)
    out["eac_events"] = eac_clean
    return out


def merge_eac_events(
    prior_events: Sequence[dict[str, Any]] | None,
    fresh_flagged: Sequence[dict[str, Any]] | None,
    now_ts: float,
    keep_hours: int = 48,
) -> list[dict[str, Any]]:
    """Merge prior persisted EAC events with fresh CCAM flagged events, deduplicated by (timeframe, anchor_close_ts)."""
    cutoff = int(now_ts) - int(keep_hours) * 3600
    merged: dict[tuple[str, int], dict[str, Any]] = {}
    for src in (prior_events or (), fresh_flagged or ()):
        for ev in src:
            ve = _valid_eac_event(ev)
            if ve is None or ve["anchor_close_ts"] < cutoff:
                continue
            merged[(ve["timeframe"], ve["anchor_close_ts"])] = ve
    return [merged[k] for k in sorted(merged, key=lambda k: (k[1], k[0]))]


def merge_1m_rows(
    prior: Sequence[Sequence[Any]] | None,
    fresh: Sequence[Sequence[Any]] | None,
    now_ts: float,
    keep_hours: int = 48,
) -> list[list[Any]]:
    """Merge closed 1m rows by open_ts, preferring fresh valid rows, pruned to rolling keep_hours."""
    cutoff_lo = int(now_ts) - int(keep_hours) * 3600
    cutoff_hi = int(now_ts) - 60
    by_ts: dict[int, list[Any]] = {}
    for src in (prior or (), fresh or ()):
        for r in src:
            v = _valid_1m_row(r)
            if v is None:
                continue
            ts = int(v[0])
            if ts < cutoff_lo or ts > cutoff_hi:
                continue
            by_ts[ts] = v
    return [by_ts[t] for t in sorted(by_ts)]


def build_history_1m_payload(
    bin_rows: list[list[Any]],
    okx_rows: list[list[Any]],
    now_ts: float,
    eac_events: Sequence[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "updated_at_utc": to_iso_utc(now_ts),
        "updated_at_sgt": to_iso_sgt(now_ts),
        "columns": list(HISTORY_COLUMNS),
        "binance_btcusdt_spot_1m": bin_rows,
        "okx_btcusdt_swap_1m": okx_rows,
        "eac_events": list(eac_events or []),
    }


def aggregate_1m_bars(
    bars_1m: Sequence[Sequence[Any]] | None,
    minutes: int,
    now_ts: float,
) -> tuple[list[list[Any]], list[Any]]:
    """Aggregate strictly closed, aligned, complete 1m bars into `minutes`-minute buckets.

    Returns (agg_bars, coverage_row) where coverage_row is:
      [status, step_sec, usable_buckets, dropped_partial, missing_minutes, conflicts, first_open_ts, last_close_ts, dropped_edge_partial, dropped_internal_gap]
    """
    if minutes <= 0:
        return [], ["invalid", 0, 0, 0, 0, 0, None, None, 0, 0]
    step = int(minutes) * 60
    clean: dict[int, list[Any]] = {}
    conflicts = 0
    for b in bars_1m or ():
        v = _valid_1m_row(b)
        if v is None:
            continue
        ts = int(v[0])
        if ts + 60 > float(now_ts):
            continue
        if ts in clean:
            if clean[ts] != v:
                conflicts += 1
                clean.pop(ts, None)
            continue
        clean[ts] = v

    if not clean:
        st = "conflict" if conflicts else "empty"
        return [], [st, step, 0, 0, 0, conflicts, None, None, 0, 0]

    buckets: dict[int, dict[int, list[Any]]] = {}
    for ts, v in clean.items():
        buckets.setdefault((ts // step) * step, {})[ts] = v

    sorted_b = sorted(buckets)
    first_bucket_ts = sorted_b[0]
    min_clean_ts = min(clean)

    out: list[list[Any]] = []
    dropped_edge_partial = 0
    dropped_internal_gap = 0
    missing_minutes = 0
    for b_ts in sorted_b:
        if b_ts + step > float(now_ts):
            continue  # strictly skip forming bucket
        bmap = buckets[b_ts]
        req = [b_ts + i * 60 for i in range(minutes)]
        missing_slots = [t for t in req if t not in bmap]
        if missing_slots:
            missing_minutes += len(missing_slots)
            is_leading_edge = (
                b_ts == first_bucket_ts
                and all(t < min_clean_ts for t in missing_slots)
            )
            if is_leading_edge:
                dropped_edge_partial += 1
            else:
                dropped_internal_gap += 1
            continue
        ordered = [bmap[t] for t in req]
        trades_sum = (
            sum(int(x[8]) for x in ordered)
            if all(x[8] is not None for x in ordered)
            else None
        )
        out.append([
            b_ts,
            float(ordered[0][1]),
            max(float(x[2]) for x in ordered),
            min(float(x[3]) for x in ordered),
            float(ordered[-1][4]),
            sum(float(x[5]) for x in ordered),
            sum(float(x[6]) for x in ordered),
            sum(float(x[7]) for x in ordered),
            trades_sum,
        ])

    dropped_partial = dropped_edge_partial + dropped_internal_gap
    status = "complete" if (out and dropped_internal_gap == 0 and conflicts == 0) else ("partial" if out else "empty")
    cov = [
        status,
        step,
        len(out),
        dropped_partial,
        missing_minutes,
        conflicts,
        out[0][0] if out else None,
        (out[-1][0] + step) if out else None,
        dropped_edge_partial,
        dropped_internal_gap,
    ]
    return out, cov


def latest_bar_row(
    bars: Sequence[Sequence[Any]] | None,
    step_sec: int,
    has_taker: bool = True,
    has_trades: bool = True,
) -> list[Any] | None:
    """Return [open_ts, close_ts, o, h, l, c, vol_btc, quote_vol, taker_buy_btc, taker_sell_btc, signed_delta_btc, trades, ret_pct, range_pct, prev_close, open_to_close_pct]."""
    if not bars:
        return None
    last = bars[-1]
    prev_c = float(bars[-2][4]) if len(bars) >= 2 else float(last[1])
    o, h, l, c = float(last[1]), float(last[2]), float(last[3]), float(last[4])
    vol = float(last[5])
    qv = float(last[6]) if len(last) >= 7 else 0.0
    tbv = float(last[7]) if len(last) >= 8 else 0.0
    trades = int(last[8]) if (has_trades and len(last) >= 9 and last[8] is not None) else None
    t_buy: float | None = tbv if (has_taker and (tbv > 0.0 or vol == 0.0)) else None
    t_sell: float | None = (vol - t_buy) if t_buy is not None else None
    delta: float | None = (t_buy - t_sell) if (t_buy is not None and t_sell is not None) else None
    ret_pct = ((c / prev_c) - 1.0) * 100.0 if prev_c > 0 else None
    o2c_pct = ((c / o) - 1.0) * 100.0 if o > 0 else None
    rng_pct = ((h - l) / o * 100.0) if o > 0 else None
    return [
        int(last[0]),
        int(last[0]) + int(step_sec),
        _r(o, 2),
        _r(h, 2),
        _r(l, 2),
        _r(c, 2),
        _r(vol, 4),
        _r(qv, 2),
        _r(t_buy, 4),
        _r(t_sell, 4),
        _r(delta, 4),
        trades,
        _r(ret_pct, 4),
        _r(rng_pct, 4),
        _r(prev_c, 2),
        _r(o2c_pct, 4),
    ]


def _to_kline_bars(rows: Sequence[Sequence[Any]], step_sec: int) -> list[KlineBar]:
    return [
        KlineBar(
            open_ts=int(r[0]),
            close_ts=int(r[0]) + int(step_sec) - 1,
            open=float(r[1]),
            high=float(r[2]),
            low=float(r[3]),
            close=float(r[4]),
            volume=float(r[5]),
            taker_buy_base=float(r[7]) if len(r) >= 8 else 0.0,
        )
        for r in rows
    ]


def crash_evidence_row(
    bars: Sequence[Sequence[Any]] | None,
    step_sec: int,
    has_taker: bool = True,
) -> list[Any] | None:
    """Return [status, open_ts, close_ts, ret_pct, range_pct, atr14, atr14_chg_pct, rel_vol, taker_sell_share_pct, flags, prev_close, open_to_close_pct]."""
    if not bars or len(bars) < 2:
        return None
    last, prev = bars[-1], bars[-2]
    o, h, l, c, v = float(last[1]), float(last[2]), float(last[3]), float(last[4]), float(last[5])
    prev_c = float(prev[4])
    ret_pct = ((c / prev_c) - 1.0) * 100.0 if prev_c > 0 else None
    o2c_pct = ((c / o) - 1.0) * 100.0 if o > 0 else None
    rng_pct = ((h - l) / o * 100.0) if o > 0 else None

    kb = _to_kline_bars(bars, step_sec)
    atr_cur = wilder_atr(kb, 14) if len(kb) >= 15 else None
    atr_prev = wilder_atr(kb[:-1], 14) if len(kb) >= 16 else None
    atr_chg_pct = ((atr_cur / atr_prev) - 1.0) * 100.0 if (atr_cur is not None and atr_prev and atr_prev > 0) else None

    base_vols = [float(b[5]) for b in bars[-21:-1]] if len(bars) >= 6 else []
    avg_base = (sum(base_vols) / len(base_vols)) if base_vols else None
    rel_vol = (v / avg_base) if (avg_base and avg_base > 0) else None

    taker_sell_share: float | None = None
    if has_taker and len(last) >= 8 and v > 0:
        taker_sell_share = max(0.0, min(100.0, (v - float(last[7])) / v * 100.0))

    flags: list[str] = []
    if ret_pct is not None and ret_pct <= -0.5:
        flags.append("downside_accel")
    if rel_vol is not None and rel_vol >= 2.5:
        flags.append("vol_spike")
    if atr_chg_pct is not None and atr_chg_pct >= 15.0:
        flags.append("atr_expand")
    if taker_sell_share is not None and taker_sell_share >= 65.0:
        flags.append("taker_sell_pressure")

    return [
        "EARLY_WARNING" if flags else "NORMAL",
        int(last[0]),
        int(last[0]) + int(step_sec),
        _r(ret_pct, 4),
        _r(rng_pct, 4),
        _r(atr_cur, 2),
        _r(atr_chg_pct, 2),
        _r(rel_vol, 2),
        _r(taker_sell_share, 2),
        flags,
        _r(prev_c, 2),
        _r(o2c_pct, 4),
    ]


def evaluate_ccam(
    bin_1m_closed: Sequence[Sequence[Any]] | None,
    specs: Sequence[tuple[str, int, int]],
    now_ts: float,
    vol_mult: float = 2.5,
    ret_thresh_pct: float = 0.5,
    taker_sell_thresh: float = 65.0,
) -> tuple[list[list[Any]], list[dict[str, Any]]]:
    """Evaluate final 10% close window (1h=6m, 4h=24m, 1d=144m).

    Each row: [label, status, close_ts, tail_mins, covered_mins, missing_mins, tail_ret_pct, tail_vol_btc, tail_delta_btc, taker_sell_share_pct, rel_vol, anomalies]
    """
    by_ts = {
        int(b[0]): b
        for b in (bin_1m_closed or ())
        if int(b[0]) % 60 == 0 and int(b[0]) + 60 <= float(now_ts)
    }
    rows: list[list[Any]] = []
    flagged: list[dict[str, Any]] = []

    for label, step_sec, tail_mins in specs:
        close_ts = (int(now_ts) // int(step_sec)) * int(step_sec)
        start_tail = close_ts - int(tail_mins) * 60
        req_slots = [start_tail + i * 60 for i in range(int(tail_mins))]
        present = [by_ts[t] for t in req_slots if t in by_ts]
        missing_n = len(req_slots) - len(present)
        if missing_n > 0:
            rows.append([label, "UNASSESSED", close_ts, int(tail_mins), len(present), missing_n, None, None, None, None, None, []])
            continue

        base_slots = [start_tail - int(tail_mins) * 60 + i * 60 for i in range(int(tail_mins))]
        base_bars = [by_ts[t] for t in base_slots if t in by_ts]
        o_tail = float(present[0][1])
        c_tail = float(present[-1][4])
        tail_ret = ((c_tail / o_tail) - 1.0) * 100.0 if o_tail > 0 else 0.0
        tail_vol = sum(float(b[5]) for b in present)
        tail_tbv = sum(float(b[7]) for b in present)
        tail_delta = 2.0 * tail_tbv - tail_vol
        taker_sell_share = ((tail_vol - tail_tbv) / tail_vol * 100.0) if tail_vol > 0 else 50.0
        base_vol = sum(float(b[5]) for b in base_bars) if len(base_bars) == int(tail_mins) else None
        rel_vol = (tail_vol / base_vol) if (base_vol and base_vol > 0) else None

        anomalies: list[str] = []
        if abs(tail_ret) >= ret_thresh_pct:
            anomalies.append("close_window_price_move")
        if rel_vol is not None and rel_vol >= vol_mult:
            anomalies.append("close_window_vol_spike")
        if taker_sell_share >= taker_sell_thresh and tail_ret < 0:
            anomalies.append("close_window_taker_sell_pressure")

        status = "ANOMALY_FLAGGED" if anomalies else "NORMAL"
        rows.append([
            label,
            status,
            close_ts,
            int(tail_mins),
            len(present),
            0,
            _r(tail_ret, 4),
            _r(tail_vol, 4),
            _r(tail_delta, 4),
            _r(taker_sell_share, 2),
            _r(rel_vol, 2),
            anomalies,
        ])
        if anomalies:
            flagged.append({
                "timeframe": label,
                "anchor_close_ts": close_ts,
                "anchor_close_price": c_tail,
                "tail_return_pct": tail_ret,
                "anomalies": anomalies,
            })

    return rows, flagged


def evaluate_eac(
    bin_1m_closed: Sequence[Sequence[Any]] | None,
    flagged_events: Sequence[dict[str, Any]] | None,
    now_ts: float,
    horizon_min: int = 60,
) -> list[Any]:
    """Post-close Event-Anchored Clock (exact `horizon_min` consecutive closed 1m bars).

    Returns [overall_status, observatory_only, horizon_min, event_rows].
    Never shifts anchor_close_ts and never uses future bars.
    """
    if not flagged_events:
        return ["NO_QUALIFYING_EVENT", False, int(horizon_min), []]

    by_ts = {
        int(b[0]): b
        for b in (bin_1m_closed or ())
        if int(b[0]) % 60 == 0 and int(b[0]) + 60 <= float(now_ts)
    }
    event_rows: list[list[Any]] = []
    any_unresolved = False

    for ev in flagged_events:
        start_ts = int(ev["anchor_close_ts"])
        window_end_excl = start_ts + int(horizon_min) * 60
        anchor_px = float(ev["anchor_close_price"])
        tail_ret = float(ev["tail_return_pct"])
        elapsed_max = max(0, min(int(horizon_min), (int(now_ts) - start_ts) // 60))
        req_slots = [start_ts + i * 60 for i in range(elapsed_max) if (start_ts + i * 60) < window_end_excl]
        present = [by_ts[t] for t in req_slots if t in by_ts]
        missing_n = len(req_slots) - len(present)

        post_ret: float | None = None
        post_delta: float | None = None
        if present:
            last_c = float(present[-1][4])
            post_ret = ((last_c / anchor_px) - 1.0) * 100.0 if anchor_px > 0 else None
            post_vol = sum(float(b[5]) for b in present)
            post_tbv = sum(float(b[7]) for b in present)
            post_delta = 2.0 * post_tbv - post_vol

        outcome = "pending"
        if missing_n > 0:
            state = "UNRESOLVED_GAP"
            any_unresolved = True
        elif elapsed_max < int(horizon_min):
            state = "PENDING"
            any_unresolved = True
        else:
            state = "RESOLVED"
            if post_ret is not None:
                if (tail_ret < 0 and post_ret > 0.1) or (tail_ret > 0 and post_ret < -0.1):
                    outcome = "reversed"
                else:
                    outcome = "held"

        event_rows.append([
            str(ev["timeframe"]),
            start_ts,
            _r(anchor_px, 2),
            state,
            outcome,
            elapsed_max,
            len(present),
            missing_n,
            _r(post_ret, 4),
            _r(post_delta, 4),
            list(ev.get("anomalies") or []),
            start_ts,
            window_end_excl,
        ])

    return [
        "OBSERVATORY_ONLY" if any_unresolved else "RESOLVED",
        any_unresolved,
        int(horizon_min),
        event_rows,
    ]
