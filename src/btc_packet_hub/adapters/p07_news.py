"""Adapter for P07 (btc-news-radar collector_status, source_health, latest_news)."""

from __future__ import annotations

from typing import Any

from btc_packet_hub.envelope import (
    count_statuses,
    make_metric,
    make_spoke_health,
    str_list,
    str_or_none,
)
from btc_packet_hub.timefmt import is_finite_number, num_or_none, parse_iso_utc, to_iso_sgt, to_iso_utc


def normalize_p07(
    status_doc: dict[str, Any] | None,
    health_doc: dict[str, Any] | None,
    latest_doc: dict[str, Any] | None,
    errors: dict[str, str | None],
    now_ts: float,
    cfg: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    src_cfg = cfg["sources"]["p07"]
    max_age_h = float(cfg["spoke_max_age_h"]["p07"])
    skew_s = float(cfg.get("future_skew_s", 600.0))
    future_cutoff_s = float(cfg.get("news_future_cutoff_s", 300.0))
    recent_limit = int(cfg.get("news_recent_limit", 25))

    metrics: dict[str, dict[str, Any]] = {}
    recent_items: list[dict[str, Any]] = []
    scheduled_future_items: list[dict[str, Any]] = []

    st = status_doc if isinstance(status_doc, dict) else {}
    hd = health_doc if isinstance(health_doc, dict) else {}
    ld = latest_doc if isinstance(latest_doc, dict) else {}

    all_missing = status_doc is None and health_doc is None and latest_doc is None
    last_ok_ts = parse_iso_utc(st.get("last_successful_cycle_at_utc") or ld.get("last_successful_cycle_at_utc"))
    gen_ts = parse_iso_utc(st.get("generated_at_utc") or ld.get("generated_at_utc") or hd.get("generated_at_utc"))
    ref_ts = last_ok_ts or gen_ts

    reasons: list[str] = []
    secondary: list[str] = []
    for k, err in errors.items():
        if err:
            reasons.append(f"{k}:{err}")

    spoke_stale = False
    if not all_missing:
        if ref_ts is None:
            spoke_stale = True
            reasons.append("missing_last_successful_cycle_ts")
        elif ref_ts > now_ts + skew_s:
            spoke_stale = True
            reasons.append("cycle_ts_in_future")
        elif (now_ts - ref_ts) / 3600.0 > max_age_h:
            spoke_stale = True
            reasons.append(f"cycle_age_{(now_ts - ref_ts) / 3600.0:.2f}h_exceeds_{max_age_h:.1f}h")

    # Partition news items cleanly: past/current vs future-dated scheduled notices.
    past_items: list[dict[str, Any]] = []
    for it in (ld.get("items") or []) if latest_doc is not None else []:
        if not isinstance(it, dict):
            continue
        pub_ts = parse_iso_utc(it.get("published_at_utc"))
        seen_ts = parse_iso_utc(it.get("first_seen_at_utc"))
        src = it.get("source") if isinstance(it.get("source"), dict) else {}
        compact = {
            "item_id": str_or_none(it.get("item_id")),
            "source_id": str_or_none(src.get("source_id")),
            "source_tier": str_or_none(src.get("tier")),
            "published_at_utc": to_iso_utc(pub_ts),
            "published_at_sgt": to_iso_sgt(pub_ts),
            "first_seen_at_utc": to_iso_utc(seen_ts),
            "title": str_or_none(it.get("title")),
            "canonical_url": str_or_none(it.get("canonical_url") or it.get("original_url")),
            "category_candidates": str_list(it.get("category_candidates")),
            "category_origin": str_or_none(it.get("category_origin")) or "rule_based_heuristic",
            "is_commentary_like": bool(it.get("is_commentary_like")),
            "is_backfill": bool(it.get("is_backfill")),
            "related_cluster_id": str_or_none(it.get("related_cluster_id")),
            "verification_status": str_or_none(it.get("verification_status")) or "NOT_VERIFIED_BY_COLLECTOR",
            "verbatim_upstream_text": True,
        }
        if pub_ts is not None and pub_ts > now_ts + future_cutoff_s:
            scheduled_future_items.append(compact)
        else:
            past_items.append(compact)

    recent_items = past_items[:recent_limit]

    # Failed enabled sources from source_health.json
    failed_source_ids: list[str] = []
    if health_doc is not None:
        for srec in hd.get("sources") or []:
            if not isinstance(srec, dict) or not srec.get("enabled"):
                continue
            sst = (str_or_none(srec.get("status")) or "UNKNOWN").upper()
            if sst not in ("HEALTHY", "UNCHANGED_304"):
                sid = str_or_none(srec.get("source_id")) or "unknown"
                failed_source_ids.append(sid)

    overall_raw = (str_or_none(st.get("overall_status")) or str_or_none(ld.get("collector_status")) or "").upper() or None
    if overall_raw and overall_raw != "HEALTHY":
        reasons.append(f"upstream_overall_status:{overall_raw}")
    if failed_source_ids:
        reasons.append(f"failed_enabled_sources:{','.join(failed_source_ids)}")

    def put(key: str, val: Any, unit: str, up_path: str, epi: str = "OBSERVED", ts: float | None = None, mr: str | None = None) -> None:
        use_ts = ts if ts is not None else ref_ts
        metrics[key] = make_metric(
            value=val,
            unit=unit,
            source=f"p07:{up_path}",
            epistemic_class=epi,
            as_of_ts=use_ts,
            now_ts=now_ts,
            max_age_h=max_age_h,
            future_skew_s=skew_s,
            scope="btc_news_radar",
            cadence="news_cycle",
            spoke_stale=(spoke_stale and not all_missing),
            missing_reason=mr or ("spoke_offline" if all_missing else None),
        )

    st_mr = errors.get("status") if status_doc is None else None
    ld_mr = errors.get("latest") if latest_doc is None else None
    hd_mr = errors.get("health") if health_doc is None else None

    put("news.p07.collector_overall_status", overall_raw, "label_neutral", "collector_status.overall_status", mr=st_mr)
    for fld in (
        "enabled_sources_count",
        "healthy_sources_count",
        "degraded_sources_count",
        "failed_sources_count",
        "new_items_count",
        "fetched_items_count",
        "duplicate_items_count",
    ):
        v = int(st[fld]) if is_finite_number(st.get(fld)) else None
        put(f"news.p07.{fld}", v, "count", f"collector_status.{fld}", mr=st_mr)

    if latest_doc is not None:
        total_items = len(ld.get("items") or [])
        t1_cnt = sum(1 for x in past_items if x.get("source_tier") == "T1")
        comm_cnt = sum(1 for x in past_items if x.get("is_commentary_like"))
        put("news.p07.latest_item_count", total_items, "count", "latest_news.items", epi="DERIVED", ts=gen_ts or ref_ts)
        put("news.p07.past_item_count", len(past_items), "count", "latest_news.items[past]", epi="DERIVED", ts=gen_ts or ref_ts)
        put("news.p07.future_scheduled_count", len(scheduled_future_items), "count", "latest_news.items[future]", epi="DERIVED", ts=gen_ts or ref_ts)
        put("news.p07.t1_item_count", t1_cnt, "count", "latest_news.items[past,T1]", epi="DERIVED", ts=gen_ts or ref_ts)
        put("news.p07.commentary_like_count", comm_cnt, "count", "latest_news.items[past,commentary]", epi="DERIVED", ts=gen_ts or ref_ts)
    else:
        for kn in ("latest_item_count", "past_item_count", "future_scheduled_count", "t1_item_count", "commentary_like_count"):
            put(f"news.p07.{kn}", None, "count", "latest_news.items", epi="DERIVED", mr=ld_mr)

    put(
        "news.p07.failed_source_ids",
        failed_source_ids if health_doc is not None else None,
        "list_ids",
        "source_health.sources[failed]",
        epi="DERIVED",
        ts=parse_iso_utc(hd.get("generated_at_utc")) or ref_ts,
        mr=hd_mr,
    )

    counts = count_statuses(metrics)
    partial = bool(
        status_doc is None
        or health_doc is None
        or latest_doc is None
        or (overall_raw and overall_raw != "HEALTHY")
        or bool(failed_source_ids)
    )
    if all_missing:
        spoke_status = "OFFLINE"
    elif spoke_stale:
        spoke_status = "STALE"
        if partial:
            secondary.append("DEGRADED")
    elif partial:
        spoke_status = "DEGRADED"
    else:
        spoke_status = "OK"

    fetch_err = "; ".join(f"{k}: {v}" for k, v in errors.items() if v) or None
    health = make_spoke_health(
        spoke_id="p07",
        name=src_cfg["name"],
        enabled=True,
        required=bool(src_cfg.get("required", True)),
        status=spoke_status,
        secondary_statuses=secondary,
        fetch_error=fetch_err,
        urls=[src_cfg["status_url"], src_cfg["health_url"], src_cfg["latest_url"]],
        upstream_schema_version=str_or_none(st.get("schema_version") or ld.get("schema_version")),
        upstream_version_or_batch=str_or_none(st.get("collector_version")),
        built_ts=ref_ts,
        now_ts=now_ts,
        max_age_h=max_age_h,
        upstream_complete=(not partial) if not all_missing else None,
        upstream_gaps=failed_source_ids,
        metrics_counts=counts,
        reasons=reasons,
    )
    news_section = {
        "metrics": metrics,
        "recent_items": recent_items,
        "scheduled_future_items": scheduled_future_items,
    }
    return health, news_section
