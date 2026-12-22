"""Master packet orchestrator: combines P02, P17, P07, optional P03 into master_packet_v1."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

from btc_packet_hub import PACKET_NAME, SCHEMA_VERSION
from btc_packet_hub.adapters import p02_nav, p03_gate, p07_news, p17_coinglass
from btc_packet_hub.crosscheck import build_cross_checks
from btc_packet_hub.fetcher import fetch_json_url, read_json_file
from btc_packet_hub.timefmt import UTC, to_display_dual, to_iso_sgt, to_iso_utc

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "contract_v1.json"

ALL_SECTIONS = (
    "structure",
    "spot_flow",
    "derivs",
    "onchain",
    "flows",
    "macro",
    "network",
    "news",
    "reference_p03",
)


def load_contract(path: Path | None = None) -> dict[str, Any]:
    target = path or DEFAULT_CONFIG_PATH
    return json.loads(target.read_text(encoding="utf-8-sig"))


def build_master_packet(
    *,
    p02_payload: dict[str, Any] | None = None,
    p02_error: str | None = None,
    p17_payload: dict[str, Any] | None = None,
    p17_error: str | None = None,
    p07_status: dict[str, Any] | None = None,
    p07_health: dict[str, Any] | None = None,
    p07_latest: dict[str, Any] | None = None,
    p07_errors: dict[str, str | None] | None = None,
    p03_pack: dict[str, Any] | None = None,
    p03_metrics: dict[str, Any] | None = None,
    p03_pack_error: str | None = None,
    p03_metrics_error: str | None = None,
    include_p03: bool = True,
    now_ts: float | None = None,
    pack_no: int = 1,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    ts = float(now_ts) if now_ts is not None else dt.datetime.now(UTC).timestamp()
    cfg = config or load_contract()

    h02, s02 = p02_nav.normalize_p02(p02_payload, p02_error, ts, cfg)
    h17, s17 = p17_coinglass.normalize_p17(p17_payload, p17_error, ts, cfg)
    h07, news_sec = p07_news.normalize_p07(
        p07_status,
        p07_health,
        p07_latest,
        p07_errors or {"status": None, "health": None, "latest": None},
        ts,
        cfg,
    )
    h03, s03 = p03_gate.normalize_p03(
        p03_pack,
        p03_metrics,
        p03_pack_error,
        p03_metrics_error,
        ts,
        cfg,
        enabled=include_p03,
    )

    sections: dict[str, Any] = {name: {} for name in ALL_SECTIONS}
    for sec_name, bucket in s02.items():
        sections[sec_name].update(bucket)
    for sec_name, bucket in s17.items():
        sections[sec_name].update(bucket)
    sections["news"] = news_sec
    sections["reference_p03"] = s03

    # Build flat O(1) lookup index using RFC 6901 JSON Pointer paths (dots inside metric keys stay unambiguous).
    metrics_index: dict[str, str] = {}
    for sec_name, body in sections.items():
        if sec_name == "news":
            for k in (body.get("metrics") or {}).keys():
                metrics_index[k] = f"/sections/news/metrics/{k}"
        else:
            for k in body.keys():
                metrics_index[k] = f"/sections/{sec_name}/{k}"

    cross_checks = build_cross_checks(sections, cfg)

    spokes = {"p02": h02, "p17": h17, "p07": h07, "p03": h03}

    # Collect truthful gaps (spoke-level + MISSING/CONFLICT/STALE metrics).
    gaps: list[str] = []
    for sid, sp in spokes.items():
        if not sp["enabled"]:
            continue
        if sp["status"] != "OK":
            gaps.append(f"{sid}:{sp['status']}")
        for s2 in sp.get("secondary_statuses") or []:
            gaps.append(f"{sid}:{s2}")
    for sec_name, body in sections.items():
        m_map = body.get("metrics") if sec_name == "news" else body
        for mkey, env in m_map.items():
            if env["status"] in ("MISSING", "CONFLICT"):
                gaps.append(f"{mkey}:{env['status']}")
    for xc in cross_checks:
        if xc["status"] == "CONFLICT":
            gaps.append(f"crosscheck:{xc['id']}:CONFLICT")

    req_statuses = [sp["status"] for sp in spokes.values() if sp["required"] and sp["enabled"]]
    if all(s == "OFFLINE" for s in req_statuses):
        hub_status = "OFFLINE"
    elif any(s != "OK" for s in req_statuses) or gaps:
        hub_status = "DEGRADED"
    else:
        hub_status = "OK"

    complete = hub_status == "OK" and len(gaps) == 0

    flags = [
        "strict_non_blending: vendor namespaces kept separate (nav, nav_cg, p17, p07, p03)",
        "fail_closed: missing values remain null with status MISSING; never defaulted to zero",
        "timezone_policy: UTC and SGT (UTC+08:00) only",
        "neutral_telemetry: directional and judgement labels excluded from normalized metrics",
        "p03_circularity_guard: p03 ETF flows excluded because upstream copies P02",
    ]

    return {
        "schema_name": PACKET_NAME,
        "schema_version": SCHEMA_VERSION,
        "pack_no": int(pack_no),
        "generated_at_utc": to_iso_utc(ts),
        "generated_at_sgt": to_iso_sgt(ts),
        "generated_display": to_display_dual(ts),
        "hub_status": hub_status,
        "complete": complete,
        "gaps": gaps,
        "non_blending_policy": "STRICT_SEPARATE_VENDORS",
        "spokes": spokes,
        "sections": sections,
        "metrics_index": metrics_index,
        "cross_checks": cross_checks,
        "flags": flags,
    }


def next_pack_no(existing_path: Path | None) -> int:
    """Return existing pack_no + 1 from prior packet JSON, or 1 if absent/invalid."""
    if existing_path is None or not existing_path.exists():
        return 1
    data, _ = read_json_file(existing_path)
    prev = data.get("pack_no") if isinstance(data, dict) else None
    if isinstance(prev, int) and not isinstance(prev, bool) and prev >= 1:
        return prev + 1
    return 1


def fetch_and_build(
    *,
    include_p03: bool = True,
    offline_dir: Path | None = None,
    config: dict[str, Any] | None = None,
    now_ts: float | None = None,
    pack_no: int = 1,
) -> dict[str, Any]:
    cfg = config or load_contract()
    sc = cfg["sources"]

    if offline_dir is not None:
        d = Path(offline_dir)
        p02_d, p02_e = read_json_file(d / "p02_metrics.json")
        p17_d, p17_e = read_json_file(d / "p17_latest.json")
        p07_st, p07_st_e = read_json_file(d / "p07_collector_status.json")
        p07_hd, p07_hd_e = read_json_file(d / "p07_source_health.json")
        p07_ld, p07_ld_e = read_json_file(d / "p07_latest_news.json")
        if include_p03:
            p03_pk, p03_pk_e = read_json_file(d / "p03_pack.json")
            p03_mt, p03_mt_e = read_json_file(d / "p03_metrics.json")
        else:
            p03_pk = p03_mt = None
            p03_pk_e = p03_mt_e = None
    else:
        p02_d, p02_e = fetch_json_url(sc["p02"]["metrics_url"])
        p17_d, p17_e = fetch_json_url(sc["p17"]["latest_url"])
        p07_st, p07_st_e = fetch_json_url(sc["p07"]["status_url"])
        p07_hd, p07_hd_e = fetch_json_url(sc["p07"]["health_url"])
        p07_ld, p07_ld_e = fetch_json_url(sc["p07"]["latest_url"])
        if include_p03:
            p03_pk, p03_pk_e = fetch_json_url(sc["p03"]["pack_url"])
            p03_mt, p03_mt_e = fetch_json_url(sc["p03"]["metrics_url"])
        else:
            p03_pk = p03_mt = None
            p03_pk_e = p03_mt_e = None

    return build_master_packet(
        p02_payload=p02_d,
        p02_error=p02_e,
        p17_payload=p17_d,
        p17_error=p17_e,
        p07_status=p07_st,
        p07_health=p07_hd,
        p07_latest=p07_ld,
        p07_errors={"status": p07_st_e, "health": p07_hd_e, "latest": p07_ld_e},
        p03_pack=p03_pk,
        p03_metrics=p03_mt,
        p03_pack_error=p03_pk_e,
        p03_metrics_error=p03_mt_e,
        include_p03=include_p03,
        now_ts=now_ts,
        pack_no=pack_no,
        config=cfg,
    )
