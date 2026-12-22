"""Optional read-only adapter for P03 (BTC-GATE-Protocol pack.json + metrics.json).

Deliberately excludes:
- macro.etf_flows (circular copy of P02 BTC-AI-Navigator)
- verdict, reason, layer_t.state, layer_e.state (judgement/directional labels)
"""

from __future__ import annotations

from typing import Any

from btc_packet_hub.envelope import (
    count_statuses,
    get_nested,
    make_metric,
    make_spoke_health,
    str_list,
    str_or_none,
)
from btc_packet_hub.timefmt import epoch_seconds, is_finite_number, num_or_none, parse_iso_utc


def normalize_p03(
    pack_doc: dict[str, Any] | None,
    metrics_doc: dict[str, Any] | None,
    pack_err: str | None,
    metrics_err: str | None,
    now_ts: float,
    cfg: dict[str, Any],
    *,
    enabled: bool = True,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    src_cfg = cfg["sources"]["p03"]
    max_age_h = float(cfg["spoke_max_age_h"]["p03"])
    m_ages = cfg["metric_max_age_h"]
    skew_s = float(cfg.get("future_skew_s", 600.0))

    section: dict[str, dict[str, Any]] = {}
    if not enabled:
        health = make_spoke_health(
            spoke_id="p03",
            name=src_cfg["name"],
            enabled=False,
            required=False,
            status="DISABLED",
            urls=[src_cfg["pack_url"], src_cfg["metrics_url"]],
            max_age_h=max_age_h,
            reasons=["disabled_by_flag"],
        )
        return health, section

    pk = pack_doc if isinstance(pack_doc, dict) else {}
    mt = metrics_doc if isinstance(metrics_doc, dict) else {}

    pack_no = int(pk["report_number"]) if is_finite_number(pk.get("report_number")) else None
    metrics_pack_no = int(mt["pack_no"]) if is_finite_number(mt.get("pack_no")) else None
    pack_eval = str_or_none(pk.get("evaluated_utc"))
    metrics_eval = str_or_none(mt.get("evaluated_utc"))

    torn_reasons: list[str] = []
    if pack_doc is not None and metrics_doc is not None:
        if pack_no is not None and metrics_pack_no is not None and pack_no != metrics_pack_no:
            torn_reasons.append(f"torn_read:pack_{pack_no}_ne_metrics_{metrics_pack_no}")
        if pack_eval and metrics_eval and pack_eval != metrics_eval:
            torn_reasons.append("torn_read:evaluated_utc_mismatch")

    built_ts = epoch_seconds(mt.get("built_ts")) if mt else None
    if built_ts is None:
        built_ts = parse_iso_utc(pack_eval or metrics_eval)

    both_missing = pack_doc is None and metrics_doc is None
    reasons: list[str] = []
    secondary: list[str] = []
    if pack_err:
        reasons.append(f"pack:{pack_err}")
    if metrics_err:
        reasons.append(f"metrics:{metrics_err}")
    reasons.extend(torn_reasons)

    spoke_stale = False
    if not both_missing and not torn_reasons:
        if built_ts is None:
            spoke_stale = True
            reasons.append("missing_built_ts")
        elif built_ts > now_ts + skew_s:
            spoke_stale = True
            reasons.append("built_ts_in_future")
        elif (now_ts - built_ts) / 3600.0 > max_age_h:
            spoke_stale = True
            reasons.append(f"built_age_{(now_ts - built_ts) / 3600.0:.2f}h_exceeds_{max_age_h:.1f}h")

    gaps = str_list(mt.get("gaps")) if mt else []
    complete = mt.get("complete") if isinstance(mt.get("complete"), bool) else None
    if not both_missing and not torn_reasons:
        if complete is False:
            reasons.append("upstream_complete_false")
        if gaps:
            reasons.append(f"upstream_gaps:{','.join(gaps)}")

    torn_conflict = ";".join(torn_reasons) if torn_reasons else None
    offline_mr = f"spoke_offline:{pack_err or metrics_err or 'unavailable'}"

    def put(
        key: str,
        val: Any,
        unit: str,
        up_path: str,
        epi: str,
        ts: float | None,
        cadence: str,
        *,
        scope: str = "okx_btc_usdt",
        inherit_stale: bool = False,
        notes: list[str] | None = None,
    ) -> None:
        section[key] = make_metric(
            value=val,
            unit=unit,
            source=f"p03:{up_path}",
            epistemic_class=epi,
            as_of_ts=ts,
            now_ts=now_ts,
            max_age_h=float(m_ages[cadence]),
            future_skew_s=skew_s,
            scope=scope,
            cadence=cadence,
            spoke_stale=(spoke_stale and inherit_stale and not both_missing),
            missing_reason=(offline_mr if both_missing else None),
            conflict_reason=torn_conflict,
            notes=notes,
        )

    live_price = num_or_none(pk.get("live_price"))
    if live_price is None:
        live_price = num_or_none(get_nested(mt, "market", "live_price"))
    last_1d = pk.get("last_closed_1d") if isinstance(pk.get("last_closed_1d"), dict) else (get_nested(mt, "market", "last_closed_1d") or {})
    d1_ts = parse_iso_utc(last_1d.get("ts_utc")) or parse_iso_utc(last_1d.get("date"))
    struct = mt.get("structure") if isinstance(mt.get("structure"), dict) else {}
    anchors = pk.get("anchors") if isinstance(pk.get("anchors"), dict) else (struct.get("anchors") if isinstance(struct.get("anchors"), dict) else {})

    put("reference_p03.p03.live_price_okx_usd", live_price, "USD", "pack.live_price", "OBSERVED", built_ts, "hourly", inherit_stale=True)
    put("reference_p03.p03.last_closed_1d_close_usd", num_or_none(last_1d.get("close")), "USD", "pack.last_closed_1d.close", "OBSERVED", d1_ts, "closed_1d")
    put("reference_p03.p03.atr14_usd", num_or_none(pk.get("atr14") if pk.get("atr14") is not None else struct.get("atr14")), "USD", "pack.atr14", "DERIVED", d1_ts, "closed_1d")
    put("reference_p03.p03.ema21_usd", num_or_none(struct.get("ema21") if struct.get("ema21") is not None else get_nested(pk, "layer_t", "ema21")), "USD", "metrics.structure.ema21", "DERIVED", d1_ts, "closed_1d")
    put("reference_p03.p03.sma200_usd", num_or_none(struct.get("sma200") if struct.get("sma200") is not None else get_nested(pk, "layer_t", "sma200")), "USD", "metrics.structure.sma200", "DERIVED", d1_ts, "closed_1d")

    for anchor_name in ("resistance", "support", "invalidation"):
        anc = anchors.get(anchor_name) if isinstance(anchors.get(anchor_name), dict) else {}
        # Use d1_ts (when anchor was last confirmed on closed 1D bar), not historical pivot date.
        put(
            f"reference_p03.p03.anchor_{anchor_name}_usd",
            num_or_none(anc.get("price")),
            "USD",
            f"pack.anchors.{anchor_name}.price",
            "OBSERVED",
            d1_ts or parse_iso_utc(anc.get("date")),
            "closed_1d",
            notes=([f"anchor_date:{anc['date']}"] if isinstance(anc.get("date"), str) else None),
        )

    dxy_obj = get_nested(mt, "macro", "dxy") if isinstance(get_nested(mt, "macro", "dxy"), dict) else {}
    dfii_obj = get_nested(mt, "macro", "dfii10") if isinstance(get_nested(mt, "macro", "dfii10"), dict) else {}
    econ = pk.get("economics") if isinstance(pk.get("economics"), dict) else (mt.get("economics") if isinstance(mt.get("economics"), dict) else {})

    put("reference_p03.p03.dxy", num_or_none(dxy_obj.get("value")), "index_pts", "metrics.macro.dxy.value", "OBSERVED", parse_iso_utc(dxy_obj.get("date")), "tradfi_bday", scope="yahoo_dxy")
    put("reference_p03.p03.dfii10_pct", num_or_none(dfii_obj.get("value")), "pct", "metrics.macro.dfii10.value", "OBSERVED", parse_iso_utc(dfii_obj.get("date")), "tradfi_bday", scope="fred_dfii10")
    put("reference_p03.p03.round_trip_cost_pct", num_or_none(econ.get("round_trip_cost_pct")), "pct", "pack.economics.round_trip_cost_pct", "OBSERVED", built_ts, "event_schedule", scope="p03_config")
    put("reference_p03.p03.min_target_pct", num_or_none(econ.get("min_target_pct")), "pct", "pack.economics.min_target_pct", "OBSERVED", built_ts, "event_schedule", scope="p03_config")

    counts = count_statuses(section)
    partial = bool(pack_doc is None or metrics_doc is None or complete is False or gaps)
    if both_missing or torn_reasons:
        spoke_status = "OFFLINE"
    elif spoke_stale:
        spoke_status = "STALE"
        if partial:
            secondary.append("DEGRADED")
    elif partial:
        spoke_status = "DEGRADED"
    else:
        spoke_status = "OK"

    fetch_err = "; ".join(x for x in (pack_err, metrics_err) if x) or None
    health = make_spoke_health(
        spoke_id="p03",
        name=src_cfg["name"],
        enabled=True,
        required=False,
        status=spoke_status,
        secondary_statuses=secondary,
        fetch_error=fetch_err,
        urls=[src_cfg["pack_url"], src_cfg["metrics_url"]],
        upstream_schema_version=str_or_none(mt.get("schema_version") or pk.get("protocol_version")),
        upstream_version_or_batch=pack_no if pack_no is not None else metrics_pack_no,
        built_ts=built_ts,
        now_ts=now_ts,
        max_age_h=max_age_h,
        upstream_complete=complete,
        upstream_gaps=gaps,
        metrics_counts=counts,
        reasons=reasons,
    )
    return health, section
