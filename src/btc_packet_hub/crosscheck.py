"""Timing-gated, strictly non-blended cross-venue drift checks for M1."""

from __future__ import annotations

from typing import Any

from btc_packet_hub.timefmt import is_finite_number, parse_iso_utc


def _lookup_metric(sections: dict[str, Any], key: str) -> dict[str, Any] | None:
    for sec_name, body in sections.items():
        m = body.get("metrics") if (sec_name == "news" and isinstance(body, dict)) else body
        if isinstance(m, dict) and key in m:
            return m[key]
    return None


def _run_check(
    *,
    check_id: str,
    left_key: str,
    right_key: str,
    sections: dict[str, Any],
    max_gap_h: float,
    mode: str,
    threshold: float,
    unit: str,
    scope_note: str,
) -> dict[str, Any]:
    left = _lookup_metric(sections, left_key)
    right = _lookup_metric(sections, right_key)
    base: dict[str, Any] = {
        "id": check_id,
        "left_key": left_key,
        "right_key": right_key,
        "left_value": left.get("value") if left else None,
        "right_value": right.get("value") if right else None,
        "unit": unit,
        "scope": scope_note,
        "diff": None,
        "diff_pct": None,
        "diff_bps": None,
        "ts_gap_h": None,
        "max_gap_h": max_gap_h,
        "threshold": threshold,
        "status": "MISSING",
        "reason": None,
    }
    if left is None or right is None:
        base["reason"] = "one_or_both_metrics_absent"
        return base
    lv = left.get("value")
    rv = right.get("value")
    if not (is_finite_number(lv) and is_finite_number(rv)):
        base["reason"] = "one_or_both_values_missing"
        return base
    lts = parse_iso_utc(left.get("as_of_utc"))
    rts = parse_iso_utc(right.get("as_of_utc"))
    if lts is None or rts is None:
        base["reason"] = "one_or_both_timestamps_missing"
        return base

    gap_h = round(abs(rts - lts) / 3600.0, 2)
    base["ts_gap_h"] = gap_h
    if check_id.startswith("spot_cvd") and (lts != rts or lts % 3600 or
            left.get("scope") != right.get("scope") or
            any(e["status"] != "OK" or e["unit"] != "BTC" or
                not e["source"].startswith("binance_spot:derived:BTCUSDT.") for e in (left,right))):
        base.update(status="SKIPPED_GAP", reason="cvd_window_or_scope_mismatch")
        return base
    if gap_h > max_gap_h:
        base["status"] = "SKIPPED_GAP"
        base["reason"] = f"ts_gap_{gap_h:.2f}h_exceeds_{max_gap_h:.1f}h"
        return base

    lf, rf = float(lv), float(rv)
    diff = round(rf - lf, 6)
    base["diff"] = diff

    if mode == "pct":
        if lf == 0.0:
            base["status"] = "MISSING"
            base["reason"] = "left_value_zero_cannot_compute_pct_diff"
            return base
        diff_pct = round(((rf - lf) / abs(lf)) * 100.0, 2)
        base["diff_pct"] = diff_pct
        if abs(diff_pct) >= threshold:
            base["status"] = "CONFLICT"
            base["reason"] = f"abs_diff_{abs(diff_pct):.2f}pct_gte_{threshold:.2f}pct"
        else:
            base["status"] = "OK"
    elif mode == "bps_from_pct":
        diff_bps = round((rf - lf) * 100.0, 3)
        base["diff_bps"] = diff_bps
        if abs(diff_bps) >= threshold:
            base["status"] = "CONFLICT"
            base["reason"] = f"abs_diff_{abs(diff_bps):.3f}bps_gte_{threshold:.3f}bps"
        else:
            base["status"] = "OK"
    else:
        raise ValueError(f"Unknown cross-check mode: {mode}")

    return base


def build_cross_checks(sections: dict[str, Any], cfg: dict[str, Any]) -> list[dict[str, Any]]:
    xc = cfg.get("crosschecks") or {}
    specs = [
        ("spot_binance_vs_okx", "spot_flow.binance.spot_usd", "spot_flow.okx.spot_usd", "pct", "warn_abs_pct", "USD", "btcusdt_spot"),
        ("spot_binance_vs_coinbase", "spot_flow.binance.spot_usd", "spot_flow.coinbase.spot_usd", "pct", "warn_abs_pct", "USD", "btc_spot_vs_usd"),
        ("spot_binance_vs_kraken", "spot_flow.binance.spot_usd", "spot_flow.kraken.spot_usd", "pct", "warn_abs_pct", "USD", "btc_spot_vs_usd"),
        ("funding_okx_vs_deribit", "derivs.okx.funding_8h_pct", "derivs.deribit.funding_8h_pct", "bps_from_pct", "warn_abs_bps", "pct_per_8h", "perp_8h_funding"),
        ("spot_cvd_1h_15m_vs_1h", "spot_flow.binance.spot_cvd_1h_aligned_btc", "spot_flow.binance.spot_cvd_1h_1hbars_btc", "pct", "warn_abs_pct", "BTC", "binance_spot_1h_cvd_reconcile"),
    ]
    out: list[dict[str, Any]] = []
    for check_id, lkey, rkey, mode, thresh_key, unit, scope_note in specs:
        c = xc.get(check_id) or {}
        out.append(
            _run_check(
                check_id=check_id,
                left_key=lkey,
                right_key=rkey,
                sections=sections,
                max_gap_h=float(c.get("max_gap_h", 0.5)),
                mode=mode,
                threshold=float(c.get(thresh_key, 0.5)),
                unit=unit,
                scope_note=scope_note,
            )
        )
    return out
