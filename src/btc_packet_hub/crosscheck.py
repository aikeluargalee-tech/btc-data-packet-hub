"""Timing-gated, strictly non-blended cross-vendor drift checks."""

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
        # Both funding rates are % per 8h; 0.01% == 1.0 bps.
        diff_bps = round((rf - lf) * 100.0, 3)
        base["diff_bps"] = diff_bps
        if abs(diff_bps) >= threshold:
            base["status"] = "CONFLICT"
            base["reason"] = f"abs_diff_{abs(diff_bps):.3f}bps_gte_{threshold:.3f}bps"
        else:
            base["status"] = "OK"
    elif mode == "abs":
        if abs(diff) >= threshold:
            base["status"] = "CONFLICT"
            base["reason"] = f"abs_diff_{abs(diff):.2f}_gte_{threshold:.2f}"
        else:
            base["status"] = "OK"
    else:
        raise ValueError(f"Unknown cross-check mode: {mode}")

    return base


def build_cross_checks(sections: dict[str, Any], cfg: dict[str, Any]) -> list[dict[str, Any]]:
    xc = cfg.get("crosschecks") or {}
    specs = [
        (
            "cg_oi_usd",
            "derivs.nav_cg.oi_usd",
            "derivs.p17.oi_usd",
            "pct",
            "warn_abs_pct",
            "USD",
            "btc_all_venues",
        ),
        (
            "cg_funding_8h",
            "derivs.nav_cg.funding_8h_pct",
            "derivs.p17.funding_8h_pct",
            "bps_from_pct",
            "warn_abs_bps",
            "pct_per_8h",
            "btc_all_venues",
        ),
        (
            "cg_liq_24h_usd",
            "derivs.nav_cg.liq_total_24h_usd",
            "derivs.p17.liq_total_24h_usd",
            "pct",
            "warn_abs_pct",
            "USD",
            "btc_all_venues",
        ),
        (
            "spot_p02_vs_p17",
            "spot_flow.nav.spot_binance_usd",
            "spot_flow.p17.price_usd",
            "pct",
            "warn_abs_pct",
            "USD",
            "binance_btcusdt",
        ),
        (
            "spot_p02_vs_p03",
            "spot_flow.nav.spot_okx_usd",
            "reference_p03.p03.live_price_okx_usd",
            "pct",
            "warn_abs_pct",
            "USD",
            "okx_btc_usdt",
        ),
        (
            "fear_greed_p02_vs_p17",
            "macro.nav.fear_greed_index",
            "macro.p17.fear_greed_index",
            "abs",
            "warn_abs_diff",
            "index_0_100",
            "global_btc_sentiment",
        ),
        (
            "macro_dxy_p02_vs_p03",
            "macro.nav.dxy",
            "reference_p03.p03.dxy",
            "pct",
            "warn_abs_pct",
            "index_pts",
            "yahoo_dxy",
        ),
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
                max_gap_h=float(c.get("max_gap_h", 6.0)),
                mode=mode,
                threshold=float(c.get(thresh_key, 3.0)),
                unit=unit,
                scope_note=scope_note,
            )
        )
    return out
