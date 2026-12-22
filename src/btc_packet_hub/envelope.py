"""MetricEnvelope builder and fail-closed status evaluation."""

from __future__ import annotations

from typing import Any

from btc_packet_hub.timefmt import age_hours, is_finite_number, to_iso_sgt, to_iso_utc

VALID_EPISTEMIC = frozenset({"OBSERVED", "DERIVED", "ESTIMATED"})
VALID_STATUSES = frozenset({"OK", "STALE", "MISSING", "CONFLICT"})


def get_nested(obj: Any, *keys: str) -> Any:
    cur = obj
    for k in keys:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(k)
    return cur


def str_or_none(value: Any) -> str | None:
    if isinstance(value, str):
        s = value.strip()
        return s if s else None
    return None


def str_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [item.strip() for item in value if isinstance(item, str) and item.strip()]


def sanitize_value(value: Any) -> Any:
    """Reject NaN/Inf floats and return JSON-safe primitive or list."""
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, (int, float)):
        return value if is_finite_number(value) else None
    if isinstance(value, list):
        return [sanitize_value(x) for x in value]
    return None


def check_bounds(value: Any, bounds: tuple[float | None, float | None] | None) -> str | None:
    """Return conflict reason if numeric value falls outside closed [lo, hi] domain bounds."""
    if bounds is None or isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    lo, hi = bounds
    v = float(value)
    if lo is not None and v < lo:
        return f"value_below_min_{lo}"
    if hi is not None and v > hi:
        return f"value_above_max_{hi}"
    return None


def make_metric(
    *,
    value: Any,
    unit: str,
    source: str,
    epistemic_class: str,
    as_of_ts: float | None,
    now_ts: float,
    max_age_h: float,
    future_skew_s: float = 600.0,
    scope: str | None = None,
    cadence: str | None = None,
    spoke_stale: bool = False,
    missing_reason: str | None = None,
    conflict_reason: str | None = None,
    bounds: tuple[float | None, float | None] | None = None,
    notes: list[str] | None = None,
    verbatim_upstream_text: bool = False,
) -> dict[str, Any]:
    """Build one canonical master_packet_v1 MetricEnvelope with fail-closed status."""
    if epistemic_class not in VALID_EPISTEMIC:
        raise ValueError(f"Invalid epistemic_class: {epistemic_class}")

    clean_val = sanitize_value(value)
    age_h = age_hours(as_of_ts, now_ts)
    note_list = list(notes) if notes else []

    status = "OK"
    reason: str | None = None

    # Fail-closed precedence: CONFLICT -> MISSING -> STALE -> OK
    bound_err = check_bounds(clean_val, bounds) if conflict_reason is None else None
    if conflict_reason:
        status = "CONFLICT"
        reason = conflict_reason
    elif bound_err:
        status = "CONFLICT"
        reason = bound_err
    elif as_of_ts is not None and as_of_ts > now_ts + future_skew_s:
        status = "CONFLICT"
        reason = "timestamp_in_future"
    elif clean_val is None or (isinstance(clean_val, str) and not clean_val.strip()):
        status = "MISSING"
        reason = missing_reason or "value_absent"
        clean_val = None
    elif as_of_ts is None:
        status = "MISSING"
        reason = missing_reason or "timestamp_absent"
    elif spoke_stale:
        status = "STALE"
        reason = f"parent_spoke_stale_exceeded_max_age_h"
    elif age_h is not None and age_h > max_age_h:
        status = "STALE"
        reason = f"age_{age_h:.2f}h_exceeds_{max_age_h:.1f}h"

    env: dict[str, Any] = {
        "value": clean_val,
        "unit": unit,
        "source": source,
        "epistemic_class": epistemic_class,
        "as_of_utc": to_iso_utc(as_of_ts),
        "as_of_sgt": to_iso_sgt(as_of_ts),
        "age_h": age_h,
        "status": status,
        "scope": scope,
        "cadence": cadence,
        "reason": reason,
        "notes": note_list,
    }
    if verbatim_upstream_text:
        env["verbatim_upstream_text"] = True
    return env


def count_statuses(metrics: dict[str, dict[str, Any]]) -> dict[str, int]:
    counts = {"ok": 0, "stale": 0, "missing": 0, "conflict": 0}
    for env in metrics.values():
        st = str(env.get("status", "")).lower()
        if st in counts:
            counts[st] += 1
    return counts


def make_spoke_health(
    *,
    spoke_id: str,
    name: str,
    enabled: bool,
    required: bool,
    status: str,
    urls: list[str],
    max_age_h: float,
    built_ts: float | None = None,
    now_ts: float | None = None,
    fetch_error: str | None = None,
    secondary_statuses: list[str] | None = None,
    upstream_schema_version: str | None = None,
    upstream_version_or_batch: str | int | None = None,
    upstream_complete: bool | None = None,
    upstream_gaps: list[str] | None = None,
    payload_sha256: str | None = None,
    metrics_counts: dict[str, int] | None = None,
    reasons: list[str] | None = None,
) -> dict[str, Any]:
    age_h = age_hours(built_ts, now_ts) if (built_ts is not None and now_ts is not None) else None
    return {
        "id": spoke_id,
        "name": name,
        "enabled": enabled,
        "required": required,
        "status": status,
        "secondary_statuses": list(secondary_statuses or []),
        "fetch_error": fetch_error,
        "urls": list(urls),
        "upstream_schema_version": upstream_schema_version,
        "upstream_version_or_batch": upstream_version_or_batch,
        "built_at_utc": to_iso_utc(built_ts),
        "built_at_sgt": to_iso_sgt(built_ts),
        "age_h": age_h,
        "max_age_h": max_age_h,
        "upstream_complete": upstream_complete,
        "upstream_gaps": list(upstream_gaps or []),
        "payload_sha256": payload_sha256,
        "metrics_counts": dict(metrics_counts or {"ok": 0, "stale": 0, "missing": 0, "conflict": 0}),
        "reasons": list(reasons or []),
    }
