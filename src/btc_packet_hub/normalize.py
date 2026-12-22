"""Master packet orchestrator: combines P02, P17, P07, optional P03 into master_packet_v1."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

from btc_packet_hub import PACKET_NAME, SCHEMA_VERSION
from btc_packet_hub.adapters import p02_nav, p03_gate, p07_news, p17_coinglass
from btc_packet_hub.crosscheck import build_cross_checks
from btc_packet_hub.envelope import check_bounds, count_statuses
from btc_packet_hub.fetcher import combine_digests, fetch_json_with_meta, read_json_file, read_json_with_meta, sha256_prefixed
from btc_packet_hub.timefmt import UTC, parse_iso_utc, to_display_dual, to_iso_sgt, to_iso_utc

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


def bounds_for_metric(key: str, env: dict[str, Any]) -> tuple[float | None, float | None] | None:
    """Return physical domain bounds [lo, hi] for a canonical metric key, or None."""
    unit = env.get("unit")
    if unit in ("percentile_0_100", "index_0_100"):
        return (0.0, 100.0)
    if key.endswith("funding_8h_pct") or "funding_8h_" in key:
        return (-2.0, 2.0)
    if ".sopr" in key or key.endswith(("_sopr", ".asopr")):
        return (0.1, 10.0)
    if key.endswith(".mvrv"):
        return (0.05, 20.0)
    if key.endswith(".mvrv_z_score"):
        return (-10.0, 25.0)
    if key.endswith(".nupl"):
        return (-3.0, 1.0)
    if key.endswith("btc_gold_z52"):
        return (-15.0, 15.0)
    if key.endswith("btc_spx_corr_60d"):
        return (-1.0, 1.0)
    if key.endswith("share_volume_in_profit_ratio"):
        return (0.0, 1.0)
    if key.endswith(("supply_in_profit_pct", "taker_buy_pct", "difficulty_progress_pct", "liq_short_share_pct", "last_1d_taker_buy_ratio_pct")):
        return (0.0, 100.0)
    if key.endswith(("opt_dvol", "opt_atm_iv", "opt_skew_put_iv", "opt_skew_call_iv")):
        return (0.0, 500.0)
    if key.endswith(("hashrate_eh_s", "mempool_vsize_mb", "atr14_usd", "volume_btc", "circ_supply_btc", "stablecoin_pegged_usd", "walcl_usd_b", "tga_usd_b", "rrp_usd_b", "difficulty_remaining_blocks", "avg_block_time_sec")) or unit in ("count", "contracts"):
        return (0.0, None)
    if key.endswith((".oi_usd", ".oi_okx_usd", ".oi_deribit_usd", ".oi_okx_btc", ".oi_deribit_btc", "spot_vol_24h_usd", "fut_vol_24h_usd", "market_cap_usd", "fdv_usd", "miner_issuance_usd")) or ("l2_bid_" in key) or ("l2_ask_" in key) or key.endswith(("top_bid_wall_btc", "top_ask_wall_btc")):
        return (0.0, None)
    if unit == "USD":
        price_markers = (
            "price", "close", "sma", "ema", "vwap", "poc", "vah", "val",
            "high_24h", "low_24h", "ath", "ma200", "fractal", "anchor",
            "max_pain", "strike", "wall_usd", "realised_price", "realized_price",
            "rp_2y", "magnet_7d", "cluster_24h",
        )
        non_price_markers = ("dist", "chg", "delta", "net", "premium", "change", "cvd")
        if any(p in key for p in price_markers) and not any(n in key for n in non_price_markers):
            return (0.01, 1e8)
    return None


def apply_domain_bounds(sections: dict[str, Any], spokes: dict[str, Any]) -> None:
    """Enforce physical bounds across all normalized metrics; out-of-bounds -> CONFLICT."""
    for sec_name, body in sections.items():
        m_map = body.get("metrics") if (sec_name == "news" and isinstance(body, dict)) else body
        if not isinstance(m_map, dict):
            continue
        for key, env in m_map.items():
            if not isinstance(env, dict) or env.get("status") not in ("OK", "STALE"):
                continue
            err = check_bounds(env.get("value"), bounds_for_metric(key, env))
            if err:
                env["status"] = "CONFLICT"
                env["reason"] = err
    # Recompute spoke metric counts after bounds enforcement.
    per_spoke: dict[str, dict[str, dict[str, Any]]] = {sid: {} for sid in spokes}
    for sec_name, body in sections.items():
        m_map = body.get("metrics") if (sec_name == "news" and isinstance(body, dict)) else body
        if not isinstance(m_map, dict):
            continue
        for key, env in m_map.items():
            sid = str(env.get("source", "")).split(":", 1)[0]
            if sid in per_spoke:
                per_spoke[sid][key] = env
    for sid, bucket in per_spoke.items():
        if bucket:
            counts = count_statuses(bucket)
            spokes[sid]["metrics_counts"] = counts
            if counts["conflict"] > 0:
                sp = spokes[sid]
                sp["reasons"].append(f"metric_conflicts:{counts['conflict']}")
                if sp["status"] == "OK":
                    sp["status"] = "DEGRADED"
                elif sp["status"] == "STALE" and "DEGRADED" not in sp["secondary_statuses"]:
                    sp["secondary_statuses"].append("DEGRADED")


def compute_content_hash(
    sections: dict[str, Any],
    spokes: dict[str, Any],
) -> str:
    """Deterministic SHA-256 of normalized data excluding volatile clocks (generated_at, age_h)."""
    stripped_sections: dict[str, Any] = {}
    for sec_name, body in sections.items():
        if sec_name == "news" and isinstance(body, dict):
            m_clean = {
                k: {ek: ev for ek, ev in env.items() if ek not in ("age_h", "status", "reason")}
                for k, env in sorted((body.get("metrics") or {}).items())
            }
            stripped_sections[sec_name] = {
                "metrics": m_clean,
                "recent_items": body.get("recent_items") or [],
                "scheduled_future_items": body.get("scheduled_future_items") or [],
            }
        elif isinstance(body, dict):
            stripped_sections[sec_name] = {
                k: {ek: ev for ek, ev in env.items() if ek not in ("age_h", "status", "reason")}
                for k, env in sorted(body.items())
            }
    spoke_meta = {
        sid: {
            "enabled": sp.get("enabled"),
            "upstream_version_or_batch": sp.get("upstream_version_or_batch"),
            "built_at_utc": sp.get("built_at_utc"),
            "payload_sha256": sp.get("payload_sha256"),
        }
        for sid, sp in sorted(spokes.items())
    }
    blob = json.dumps({"sections": stripped_sections, "spokes": spoke_meta}, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return sha256_prefixed(blob.encode("utf-8"))


def build_master_packet(
    *,
    p02_payload: dict[str, Any] | None = None,
    p02_error: str | None = None,
    p02_sha256: str | None = None,
    p17_payload: dict[str, Any] | None = None,
    p17_error: str | None = None,
    p17_sha256: str | None = None,
    p07_status: dict[str, Any] | None = None,
    p07_health: dict[str, Any] | None = None,
    p07_latest: dict[str, Any] | None = None,
    p07_errors: dict[str, str | None] | None = None,
    p07_sha256: str | None = None,
    p03_pack: dict[str, Any] | None = None,
    p03_metrics: dict[str, Any] | None = None,
    p03_pack_error: str | None = None,
    p03_metrics_error: str | None = None,
    p03_sha256: str | None = None,
    include_p03: bool = True,
    now_ts: float | None = None,
    pack_no: int = 1,
    prev_content_hash: str | None = None,
    prev_last_data_change_ts: float | None = None,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    ts = float(now_ts) if now_ts is not None else dt.datetime.now(UTC).timestamp()
    cfg = config or load_contract()

    h02, s02 = p02_nav.normalize_p02(p02_payload, p02_error, ts, cfg)
    h02["payload_sha256"] = p02_sha256
    h17, s17 = p17_coinglass.normalize_p17(p17_payload, p17_error, ts, cfg)
    h17["payload_sha256"] = p17_sha256
    h07, news_sec = p07_news.normalize_p07(
        p07_status,
        p07_health,
        p07_latest,
        p07_errors or {"status": None, "health": None, "latest": None},
        ts,
        cfg,
    )
    h07["payload_sha256"] = p07_sha256
    h03, s03 = p03_gate.normalize_p03(
        p03_pack,
        p03_metrics,
        p03_pack_error,
        p03_metrics_error,
        ts,
        cfg,
        enabled=include_p03,
    )
    h03["payload_sha256"] = p03_sha256

    sections: dict[str, Any] = {name: {} for name in ALL_SECTIONS}
    for sec_name, bucket in s02.items():
        sections[sec_name].update(bucket)
    for sec_name, bucket in s17.items():
        sections[sec_name].update(bucket)
    sections["news"] = news_sec
    sections["reference_p03"] = s03

    spokes = {"p02": h02, "p17": h17, "p07": h07, "p03": h03}
    apply_domain_bounds(sections, spokes)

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

    content_hash = compute_content_hash(sections, spokes)
    upstream_unchanged = bool(prev_content_hash and prev_content_hash == content_hash)
    last_change_ts = prev_last_data_change_ts if (upstream_unchanged and prev_last_data_change_ts is not None) else ts

    return {
        "schema_name": PACKET_NAME,
        "schema_version": SCHEMA_VERSION,
        "pack_no": int(pack_no),
        "content_hash": content_hash,
        "upstream_unchanged": upstream_unchanged,
        "last_data_change_utc": to_iso_utc(last_change_ts),
        "last_data_change_sgt": to_iso_sgt(last_change_ts),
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


def load_prior_meta(existing_path: Path | None) -> tuple[int, str | None, float | None]:
    """Read (prev_pack_no, prev_content_hash, prev_last_data_change_ts) from existing packet JSON."""
    if existing_path is None or not existing_path.exists():
        return 0, None, None
    data, _ = read_json_file(existing_path)
    if not isinstance(data, dict):
        return 0, None, None
    prev_no = data.get("pack_no")
    pno = prev_no if (isinstance(prev_no, int) and not isinstance(prev_no, bool) and prev_no >= 1) else 0
    prev_hash = data.get("content_hash") if isinstance(data.get("content_hash"), str) else None
    prev_change = parse_iso_utc(data.get("last_data_change_utc") or data.get("generated_at_utc"))
    return pno, prev_hash, prev_change


def next_pack_no(existing_path: Path | None) -> int:
    """Return existing pack_no + 1 from prior packet JSON, or 1 if absent/invalid."""
    pno, _, _ = load_prior_meta(existing_path)
    return pno + 1 if pno >= 1 else 1


def fetch_and_build(
    *,
    include_p03: bool = True,
    offline_dir: Path | None = None,
    config: dict[str, Any] | None = None,
    now_ts: float | None = None,
    pack_no: int | None = None,
    existing_out_path: Path | None = None,
) -> dict[str, Any]:
    cfg = config or load_contract()
    sc = cfg["sources"]

    if offline_dir is not None:
        d = Path(offline_dir)
        p02_d, p02_e, p02_h = read_json_with_meta(d / "p02_metrics.json")
        p17_d, p17_e, p17_h = read_json_with_meta(d / "p17_latest.json")
        p07_st, p07_st_e, p07_st_h = read_json_with_meta(d / "p07_collector_status.json")
        p07_hd, p07_hd_e, p07_hd_h = read_json_with_meta(d / "p07_source_health.json")
        p07_ld, p07_ld_e, p07_ld_h = read_json_with_meta(d / "p07_latest_news.json")
        if include_p03:
            p03_pk, p03_pk_e, p03_pk_h = read_json_with_meta(d / "p03_pack.json")
            p03_mt, p03_mt_e, p03_mt_h = read_json_with_meta(d / "p03_metrics.json")
        else:
            p03_pk = p03_mt = None
            p03_pk_e = p03_mt_e = p03_pk_h = p03_mt_h = None
    else:
        p02_d, p02_e, p02_h = fetch_json_with_meta(sc["p02"]["metrics_url"])
        p17_d, p17_e, p17_h = fetch_json_with_meta(sc["p17"]["latest_url"])
        p07_st, p07_st_e, p07_st_h = fetch_json_with_meta(sc["p07"]["status_url"])
        p07_hd, p07_hd_e, p07_hd_h = fetch_json_with_meta(sc["p07"]["health_url"])
        p07_ld, p07_ld_e, p07_ld_h = fetch_json_with_meta(sc["p07"]["latest_url"])
        if include_p03:
            p03_pk, p03_pk_e, p03_pk_h = fetch_json_with_meta(sc["p03"]["pack_url"])
            p03_mt, p03_mt_e, p03_mt_h = fetch_json_with_meta(sc["p03"]["metrics_url"])
        else:
            p03_pk = p03_mt = None
            p03_pk_e = p03_mt_e = p03_pk_h = p03_mt_h = None

    prev_no, prev_hash, prev_change_ts = load_prior_meta(existing_out_path)
    p07_h = combine_digests([p07_st_h, p07_hd_h, p07_ld_h])
    p03_h = combine_digests([p03_pk_h, p03_mt_h])

    pkt = build_master_packet(
        p02_payload=p02_d,
        p02_error=p02_e,
        p02_sha256=p02_h,
        p17_payload=p17_d,
        p17_error=p17_e,
        p17_sha256=p17_h,
        p07_status=p07_st,
        p07_health=p07_hd,
        p07_latest=p07_ld,
        p07_errors={"status": p07_st_e, "health": p07_hd_e, "latest": p07_ld_e},
        p07_sha256=p07_h,
        p03_pack=p03_pk,
        p03_metrics=p03_mt,
        p03_pack_error=p03_pk_e,
        p03_metrics_error=p03_mt_e,
        p03_sha256=p03_h,
        include_p03=include_p03,
        now_ts=now_ts,
        pack_no=pack_no if pack_no is not None else (prev_no + 1 if prev_no >= 1 else 1),
        prev_content_hash=prev_hash,
        prev_last_data_change_ts=prev_change_ts,
        config=cfg,
    )
    # Keep pack_no stable when upstream content_hash is identical to prior snapshot.
    if pack_no is None and pkt["upstream_unchanged"] and prev_no >= 1:
        pkt["pack_no"] = prev_no
    return pkt
