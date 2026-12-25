"""M1 standalone orchestrator: builds master_packet_v1 directly from primary public endpoints."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

from btc_packet_hub import PACKET_NAME, SCHEMA_VERSION, intraday
from . import keyhole
from btc_packet_hub.collectors import derivs, network, news, onchain_macro, spot
from btc_packet_hub.crosscheck import build_cross_checks
from btc_packet_hub.envelope import check_bounds, count_statuses, make_metric
from btc_packet_hub.fetcher import read_json_file, sha256_prefixed, write_json_atomic
from btc_packet_hub.timefmt import UTC, parse_iso_utc, to_display_dual, to_iso_sgt, to_iso_utc

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "contract_v1.json"

HEATMAP_KEY = "derivs.hyperliquid.btc_liquidation_exposure_usd"
HEATMAP_REASON = "optional_disabled_no_verified_redistributable_market_wide_source"
HEATMAP_SOURCE = "m1:optional_capability_disabled"


def disabled_heatmap(key, env):
    return (key == HEATMAP_KEY and env["status"] == "MISSING"
            and env.get("reason") == HEATMAP_REASON and env.get("source") == HEATMAP_SOURCE
            and env["value"] is None and env.get("as_of_utc") is None)


ALL_SECTIONS = (
    "structure",
    "spot_flow",
    "derivs",
    "onchain",
    "flows",
    "macro",
    "network",
    "news",
)


def load_contract(path: Path | None = None) -> dict[str, Any]:
    target = path or DEFAULT_CONFIG_PATH
    return json.loads(target.read_text(encoding="utf-8-sig"))


def bounds_for_metric(key: str, env: dict[str, Any]) -> tuple[float | None, float | None] | None:
    unit = env.get("unit")
    if unit in ("percentile_0_100", "index_0_100"):
        return (0.0, 100.0)
    if key.endswith("funding_8h_pct"):
        return (-2.0, 2.0)
    if key.endswith(".mvrv"):
        return (0.05, 20.0)
    if key.endswith("btc_gold_z52"):
        return (-15.0, 15.0)
    if key.endswith("btc_spx_corr_60d"):
        return (-1.0, 1.0)
    if key.endswith(("taker_buy_ratio_pct", "difficulty_progress_pct")):
        return (0.0, 100.0)
    if key.endswith(("opt_dvol", "opt_atm_iv")):
        return (0.0, 500.0)
    if key.endswith(("hashrate_eh_s", "mempool_vsize_mb", "atr14_usd", "d1_volume_btc", "d1_volume_sma9_btc", "stablecoin_pegged_usd", "walcl_usd_b", "tga_usd_b", "rrp_usd_b", "difficulty_remaining_blocks", "avg_block_time_sec")) or unit in ("count", "contracts"):
        return (0.0, None)
    if key.endswith((".oi_usd", ".oi_btc", "miner_issuance_usd")) or ("l2_bid_" in key) or ("l2_ask_" in key):
        return (0.0, None)
    if unit == "USD":
        price_markers = (
            "spot_usd", "price_usd", "close_usd", "sma", "ema", "vwap", "poc", "vah", "val",
            "support", "resistance", "fractal", "sweep_low", "recent_high", "realised_price", "gold_usd",
        )
        non_price = ("dist", "chg", "delta", "net", "premium", "change", "cvd")
        if any(p in key for p in price_markers) and not any(n in key for n in non_price):
            return (0.01, 1e8)
    return None


def apply_domain_bounds(sections: dict[str, Any], spokes: dict[str, Any]) -> None:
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


def compute_content_hash(sections: dict[str, Any], spokes: dict[str, Any]) -> str:
    # Exclude volatile wall-clock fields (age_h, as_of_*, built_at_utc) so identical payloads hash identically.
    strip_keys = ("age_h", "status", "reason", "as_of_utc", "as_of_sgt")
    stripped_sections: dict[str, Any] = {}
    for sec_name, body in sections.items():
        if sec_name == "news" and isinstance(body, dict):
            m_clean = {
                k: {ek: ev for ek, ev in env.items() if ek not in strip_keys}
                for k, env in sorted((body.get("metrics") or {}).items())
            }
            items_clean = [
                {ik: iv for ik, iv in it.items() if ik != "first_seen_at_utc"}
                for it in (body.get("recent_items") or [])
            ]
            fut_clean = [
                {ik: iv for ik, iv in it.items() if ik != "first_seen_at_utc"}
                for it in (body.get("scheduled_future_items") or [])
            ]
            stripped_sections[sec_name] = {
                "metrics": m_clean,
                "recent_items": items_clean,
                "scheduled_future_items": fut_clean,
            }
        elif isinstance(body, dict):
            stripped_sections[sec_name] = {
                k: {ek: ev for ek, ev in env.items() if ek not in (
                    ("age_h", "received_utc", "received_sgt", "snapshot_state")
                    if k == keyhole.KEY else strip_keys)}
                for k, env in sorted(body.items())
            }
    spoke_meta = {
        sid: {
            "enabled": sp.get("enabled"),
            "upstream_version_or_batch": sp.get("upstream_version_or_batch"),
            "payload_sha256": sp.get("payload_sha256"),
        }
        for sid, sp in sorted(spokes.items())
    }
    blob = json.dumps({"sections": stripped_sections, "spokes": spoke_meta}, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return sha256_prefixed(blob.encode("utf-8"))


def load_prior_meta(existing_path: Path | None) -> tuple[int, str | None, float | None]:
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


def build_master_packet(
    *,
    model_reader=None,
    binance_raw: dict[str, Any] | None = None,
    spot_venues_raw: dict[str, Any] | None = None,
    okx_raw: dict[str, Any] | None = None,
    deribit_raw: dict[str, Any] | None = None,
    network_raw: dict[str, Any] | None = None,
    onchain_macro_raw: dict[str, Any] | None = None,
    news_raw: dict[str, bytes | None] | None = None,
    now_ts: float | None = None,
    pack_no: int = 1,
    prev_content_hash: str | None = None,
    prev_last_data_change_ts: float | None = None,
    config: dict[str, Any] | None = None,
    prior_history_1m: dict[str, list[list[Any]]] | None = None,
    history_1m_out: dict[str, Any] | None = None,
) -> dict[str, Any]:
    ts = float(now_ts) if now_ts is not None else dt.datetime.now(UTC).timestamp()
    cfg = config or load_contract()

    def isolated(collector, *args, raw_override, **kwargs):
        try:
            return collector(*args, raw_override=raw_override, **kwargs)
        except (TypeError, AttributeError, LookupError, ArithmeticError, ValueError) as exc:
            # Reuse the collector's empty schema without another network attempt.
            result = collector(*args, raw_override={})
            result[0].update(status="OFFLINE", reasons=["malformed_input:"+type(exc).__name__])
            return result

    prior_bin_1m = (prior_history_1m or {}).get("binance_btcusdt_spot_1m") or None
    prior_okx_1m = (prior_history_1m or {}).get("okx_btcusdt_swap_1m") or None
    prior_eac = (prior_history_1m or {}).get("eac_events") or None
    okx_ctx: dict[str, Any] = {}

    h_bin, s_bin, bin_ctx = isolated(
        spot.collect_binance_spot,
        ts,
        cfg,
        raw_override=binance_raw,
        prior_bin_1m=prior_bin_1m,
        prior_eac_events=prior_eac,
    )
    h_venues, b_venues = isolated(spot.collect_spot_venues, ts, cfg, bin_ctx, raw_override=spot_venues_raw)
    h_okx, s_okx = isolated(derivs.collect_okx_market, ts, cfg, raw_override=okx_raw, prior_okx_1m=prior_okx_1m, okx_ctx=okx_ctx)
    h_der, b_der = isolated(derivs.collect_deribit_options, ts, cfg, bin_ctx, raw_override=deribit_raw)
    h_net, b_net = isolated(network.collect_bitcoin_network, ts, cfg, raw_override=network_raw)
    h_ocm, s_ocm = isolated(onchain_macro.collect_onchain_macro, ts, cfg, bin_ctx, raw_override=onchain_macro_raw)
    h_news, news_sec = isolated(news.collect_news_rss, ts, cfg, raw_override=news_raw)

    sections: dict[str, Any] = {name: {} for name in ALL_SECTIONS}
    sections["structure"].update(s_bin["structure"])
    sections["spot_flow"].update(s_bin["spot_flow"])
    sections["spot_flow"].update(b_venues)
    sections["spot_flow"].update(s_okx["spot_flow"])
    sections["derivs"].update(s_okx["derivs"])
    sections["derivs"].update(b_der)
    sections["derivs"][HEATMAP_KEY] = make_metric(
        value=None, unit="USD", source=HEATMAP_SOURCE, epistemic_class="DERIVED",
        as_of_ts=None, now_ts=ts, max_age_h=0, scope="hyperliquid_btc_optional",
        missing_reason=HEATMAP_REASON,
        notes=["Conditional exposure unavailable. No provider observation, reference price, "
               "levels, totals, proximity or 24h/1W/1M history. No collection enabled."])
    if model_reader is not None:
        sections["derivs"][keyhole.KEY] = model_reader()

    # Wave 2: Matched 15m/1h/4h/24h positioning summary (full OI endpoints, deterministic closed-bar ts)
    if "derivs.okx.oi_15m_delta_btc" in sections["derivs"]:
        def _val(sec: str, key: str) -> Any:
            return (sections.get(sec, {}).get(key) or {}).get("value")

        oi_eps = okx_ctx.get("oi_endpoints") or {}
        b15 = _val("spot_flow", "spot_flow.binance.intraday_15m_bar")
        b1h_rows = bin_ctx.get("bars_1h") or []

        def _ret_h(n_bars: int) -> tuple[int | None, int | None, float | None]:
            if len(b1h_rows) < n_bars:
                return None, None, None
            w = b1h_rows[-n_bars:]
            basis_px = b1h_rows[-n_bars - 1].close if len(b1h_rows) >= n_bars + 1 else w[0].open
            ret = round((w[-1].close / basis_px - 1.0) * 100.0, 4) if basis_px > 0 else None
            return int(w[0].open_ts), int(w[-1].close_ts) + 1, ret

        b15_s = int(b15[0]) if isinstance(b15, list) and len(b15) > 1 else None
        b15_e = int(b15[1]) if isinstance(b15, list) and len(b15) > 1 else None
        b15_r = b15[12] if isinstance(b15, list) and len(b15) > 12 else None
        h1_s, h1_e, h1_r = _ret_h(1)
        h4_s, h4_e, h4_r = _ret_h(4)
        h24_s, h24_e, h24_r = _ret_h(24)

        def _mrow(win: str, ps: int | None, pe: int | None, pr: float | None, scvd_k: str, pcvd_k: str, ob_k: str, op_k: str) -> list[Any]:
            ep = oi_eps.get(win) or {}
            return [
                win,
                pr,
                ep.get("oi_delta_btc", _val("derivs", ob_k)),
                ep.get("oi_delta_usd"),
                ep.get("oi_delta_pct", _val("derivs", op_k)),
                _val("spot_flow", scvd_k),
                _val("derivs", pcvd_k),
                ps,
                pe,
                ep.get("oi_start_btc"),
                ep.get("oi_end_btc"),
                ep.get("oi_source"),
            ]

        matched_rows = [
            _mrow("15m", b15_s, b15_e, b15_r, "spot_flow.binance.spot_cvd_15m_btc", "derivs.okx.perp_cvd_15m_btc", "derivs.okx.oi_15m_delta_btc", "derivs.okx.oi_15m_delta_pct"),
            _mrow("1h", h1_s, h1_e, h1_r, "spot_flow.binance.spot_cvd_1h_1hbars_btc", "derivs.okx.perp_cvd_1h_1hbars_btc", "derivs.okx.oi_1h_delta_btc", "derivs.okx.oi_1h_delta_pct"),
            _mrow("4h", h4_s, h4_e, h4_r, "spot_flow.binance.spot_cvd_4h_btc", "derivs.okx.perp_cvd_4h_btc", "derivs.okx.oi_4h_delta_btc", "derivs.okx.oi_4h_delta_pct"),
            _mrow("24h", h24_s, h24_e, h24_r, "spot_flow.binance.spot_cvd_24h_btc", "derivs.okx.perp_cvd_24h_btc", "derivs.okx.oi_24h_delta_btc", "derivs.okx.oi_24h_delta_pct"),
        ]
        closed_ends = [x for x in (b15_e, h1_e, h4_e, h24_e) if x is not None]
        m_as_of = float(max(closed_ends)) if closed_ends else ts
        sections["derivs"]["derivs.matched_positioning_summary"] = make_metric(
            value=matched_rows,
            unit="rows",
            source="okx_market:derived:matched_15m_1h_4h_24h",
            epistemic_class="DERIVED",
            as_of_ts=m_as_of,
            now_ts=ts,
            max_age_h=float(cfg["metric_max_age_h"]["closed_1h"]),
            future_skew_s=float(cfg.get("future_skew_s", 600.0)),
            scope="binance_spot_vs_okx_swap",
            cadence="closed_1h",
            notes=["window, px_chg_pct (prev_close_to_close), oi_delta_btc, oi_delta_usd, oi_delta_pct, spot_cvd_btc, perp_cvd_btc, px_start_ts, px_end_ts, oi_start_btc, oi_end_btc, oi_source"],
        )

    if history_1m_out is not None:
        bin_1m_out = bin_ctx.get("bars_1m_bin") or []
        okx_1m_out = okx_ctx.get("bars_1m_okx") or []
        eac_out = bin_ctx.get("eac_events") or []
        if bin_1m_out or okx_1m_out or eac_out:
            history_1m_out.update(intraday.build_history_1m_payload(bin_1m_out, okx_1m_out, ts, eac_events=eac_out))
    sections["onchain"].update(s_ocm["onchain"])
    sections["flows"].update(s_ocm["flows"])
    sections["macro"].update(s_ocm["macro"])
    sections["network"].update(b_net)
    sections["news"] = news_sec

    spokes = {
        "binance_spot": h_bin,
        "okx_market": h_okx,
        "deribit_options": h_der,
        "spot_venues": h_venues,
        "bitcoin_network": h_net,
        "onchain_macro": h_ocm,
        "news_rss": h_news,
    }
    apply_domain_bounds(sections, spokes)

    metrics_index: dict[str, str] = {}
    for sec_name, body in sections.items():
        if sec_name == "news":
            for k in (body.get("metrics") or {}).keys():
                metrics_index[k] = f"/sections/news/metrics/{k}"
        else:
            for k in body.keys():
                metrics_index[k] = f"/sections/{sec_name}/{k}"

    cross_checks = build_cross_checks(sections, cfg)

    gaps: list[str] = []
    required_gap_spokes: dict[str, int] = {}
    for sid, sp in spokes.items():
        if sp["status"] != "OK":
            gaps.append(f"{sid}:{sp['status']}")
        for s2 in sp.get("secondary_statuses") or []:
            gaps.append(f"{sid}:{s2}")
    for sec_name, body in sections.items():
        m_map = body.get("metrics") if sec_name == "news" else body
        for mkey, env in m_map.items():
            sid = env["source"].split(":")[0]
            if env["status"] == "STALE" and spokes.get(sid, {}).get("required"):
                gaps.append(f"{mkey}:STALE")
                required_gap_spokes[sid] = required_gap_spokes.get(sid, 0) + 1
            if env["status"] in ("MISSING", "CONFLICT"):
                if (env["status"] == "MISSING" and env.get("reason") == "complete_empty_legacy_fractal"
                        and mkey in {"structure.binance.d1_fractal_upper_usd", "structure.binance.d1_fractal_lower_usd"}):
                    continue
                if sec_name == "derivs" and mkey == keyhole.KEY and env["source"] == keyhole.SOURCE:
                    continue
                if sec_name == "derivs" and disabled_heatmap(mkey, env):
                    continue
                gaps.append(f"{mkey}:{env['status']}")
                if spokes.get(sid, {}).get("required"):
                    required_gap_spokes[sid] = required_gap_spokes.get(sid, 0) + 1
    for sid, sp in spokes.items():
        sp["collection_status"] = sp["status"]
        n_req_gaps = required_gap_spokes.get(sid, 0)
        if sp["status"] == "OK" and n_req_gaps > 0:
            sp["status"] = "DEGRADED"
            sp["completeness_status"] = "INCOMPLETE"
            reasons = list(sp.get("reasons") or [])
            reasons.append(f"required_metric_gaps:{n_req_gaps}")
            sp["reasons"] = reasons
        else:
            sp["completeness_status"] = "COMPLETE" if sp["status"] == "OK" else "INCOMPLETE"
    for xc in cross_checks:
        if xc["status"] == "CONFLICT":
            gaps.append(f"crosscheck:{xc['id']}:CONFLICT")

    req_statuses = [sp["status"] for sp in spokes.values() if sp["required"]]
    if all(s == "OFFLINE" for s in req_statuses):
        hub_status = "OFFLINE"
    elif any(s != "OK" for s in req_statuses) or gaps:
        hub_status = "DEGRADED"
    else:
        hub_status = "OK"

    complete = hub_status == "OK" and len(gaps) == 0
    content_hash = compute_content_hash(sections, spokes)
    upstream_unchanged = bool(prev_content_hash and prev_content_hash == content_hash)
    last_change_ts = prev_last_data_change_ts if (upstream_unchanged and prev_last_data_change_ts is not None) else ts

    # D1: operating_state + feature_coverage
    eac_env_val = (sections["spot_flow"].get("spot_flow.binance.eac_summary") or {}).get("value")
    ccam_env_val = (sections["spot_flow"].get("spot_flow.binance.ccam_summary") or {}).get("value")
    peg_env_val = (sections["spot_flow"].get("spot_flow.stable_peg.usdt_status") or {}).get("value")
    obs_only = isinstance(eac_env_val, list) and len(eac_env_val) >= 2 and bool(eac_env_val[1])
    operating_state = "OBSERVATORY_ONLY" if obs_only else "NORMAL"
    ccam_cov = {str(r[0]): str(r[1]) for r in ccam_env_val if isinstance(r, list) and len(r) >= 2} if isinstance(ccam_env_val, list) else {}
    eac_cov = (
        {"status": str(eac_env_val[0]), "observatory_only": bool(eac_env_val[1]), "active_events": len(eac_env_val[3]) if len(eac_env_val) >= 4 and isinstance(eac_env_val[3], list) else 0}
        if isinstance(eac_env_val, list) and len(eac_env_val) >= 2
        else {"status": "UNAVAILABLE", "observatory_only": False, "active_events": 0}
    )
    feature_coverage = {
        "intraday_1m": {
            "binance_bars": len(bin_ctx.get("bars_1m_bin") or []),
            "okx_bars": len(okx_ctx.get("bars_1m_okx") or []),
            "companion_file": "history_1m.json",
        },
        "ccam": ccam_cov,
        "eac": eac_cov,
        "usdt_peg": str(peg_env_val) if peg_env_val is not None else "UNAVAILABLE",
        "news_rss": {
            "count": len(news_sec.get("recent_items") or []),
            "status": h_news["status"],
        },
    }

    # D2: true oldest/newest observation timestamps across ALL sections (clamped <= ts)
    obs_oldest: tuple[float, str] | None = None
    obs_newest: tuple[float, str] | None = None
    for sec_name, body in sections.items():
        m_map = body.get("metrics") if (sec_name == "news" and isinstance(body, dict)) else body
        if not isinstance(m_map, dict):
            continue
        for mkey, env in m_map.items():
            if not isinstance(env, dict):
                continue
            as_of_s = env.get("as_of_utc")
            if not as_of_s:
                continue
            o_ts = parse_iso_utc(as_of_s)
            if o_ts is None or o_ts > ts:
                continue
            if obs_oldest is None or o_ts < obs_oldest[0]:
                obs_oldest = (o_ts, mkey)
            if obs_newest is None or o_ts > obs_newest[0]:
                obs_newest = (o_ts, mkey)
    observation_time_range = {
        "oldest_obs_utc": to_iso_utc(obs_oldest[0]) if obs_oldest else None,
        "oldest_obs_sgt": to_iso_sgt(obs_oldest[0]) if obs_oldest else None,
        "oldest_obs_metric": obs_oldest[1] if obs_oldest else None,
        "newest_obs_utc": to_iso_utc(obs_newest[0]) if obs_newest else None,
        "newest_obs_sgt": to_iso_sgt(obs_newest[0]) if obs_newest else None,
        "newest_obs_metric": obs_newest[1] if obs_newest else None,
    }

    flags = [
        "standalone_zero_upstream_projects: direct primary public endpoints only, zero API keys",
        "strict_non_blending: venues and providers kept separate; drift checked on aligned scopes only",
        "fail_closed: missing values remain null (MISSING); domain bound violations become CONFLICT",
        "timezone_policy: UTC and SGT (UTC+08:00) only",
        "neutral_telemetry: pure factual metrics with zero judgement labels",
        f"operating_state: {operating_state}",
    ]
    if ccam_cov:
        flags.append("ccam_coverage: " + " ".join(f"{k}={v}" for k, v in ccam_cov.items()))

    return {
        "schema_name": PACKET_NAME,
        "schema_version": SCHEMA_VERSION,
        "hub_name": cfg.get("hub_name", "M1: BTC Master Data Packet Hub & MCP"),
        "pack_no": int(pack_no),
        "content_hash": content_hash,
        "upstream_unchanged": upstream_unchanged,
        "last_data_change_utc": to_iso_utc(last_change_ts),
        "last_data_change_sgt": to_iso_sgt(last_change_ts),
        "generated_at_utc": to_iso_utc(ts),
        "generated_at_sgt": to_iso_sgt(ts),
        "generated_display": to_display_dual(ts),
        "hub_status": hub_status,
        "operating_state": operating_state,
        "feature_coverage": feature_coverage,
        "observation_time_range": observation_time_range,
        "complete": complete,
        "gaps": gaps,
        "non_blending_policy": "STRICT_SEPARATE_VENDORS",
        "spokes": spokes,
        "sections": sections,
        "metrics_index": metrics_index,
        "cross_checks": cross_checks,
        "flags": flags,
    }


def fetch_and_build(
    *,
    offline_dir: Path | None = None,
    config: dict[str, Any] | None = None,
    now_ts: float | None = None,
    pack_no: int | None = None,
    existing_out_path: Path | None = None,
) -> dict[str, Any]:
    cfg = config or load_contract()
    prev_no, prev_hash, prev_change_ts = load_prior_meta(existing_out_path)

    if offline_dir is not None:
        d = Path(offline_dir)
        bundle = json.loads((d / "primary_bundle.json").read_text(encoding="utf-8-sig"))
        news_raw = {k: v.encode("utf-8") if isinstance(v, str) else None for k, v in (bundle.get("news_rss") or {}).items()}
        onm = dict(bundle.get("onchain_macro") or {})
        for fk in ("fred_dfii10", "fred_walcl", "fred_tga", "fred_rrp", "fred_hy"):
            if isinstance(onm.get(fk), str):
                onm[fk] = onm[fk].encode("utf-8")
        pkt = build_master_packet(
            binance_raw=bundle.get("binance_spot") or {},
            spot_venues_raw=bundle.get("spot_venues") or {},
            okx_raw=bundle.get("okx_market") or {},
            deribit_raw=bundle.get("deribit_options") or {},
            network_raw=bundle.get("bitcoin_network") or {},
            onchain_macro_raw=onm,
            news_raw=news_raw,
            now_ts=now_ts,
            pack_no=pack_no if pack_no is not None else (prev_no + 1 if prev_no >= 1 else 1),
            prev_content_hash=prev_hash,
            prev_last_data_change_ts=prev_change_ts,
            config=cfg,
        )
    else:
        prior = None
        hist_path = existing_out_path.parent / "history_1m.json" if existing_out_path else None
        prior_hist = intraday.load_history_1m(hist_path) if hist_path else None
        hist_out: dict[str, Any] = {}
        if existing_out_path and existing_out_path.is_file():
            try:
                prior = json.loads(existing_out_path.read_text())["sections"]["derivs"].get(keyhole.KEY)
            except (OSError, ValueError, AttributeError, KeyError, TypeError):
                pass
        pkt = build_master_packet(
            model_reader=lambda: keyhole.collect(prior),
            now_ts=now_ts,
            pack_no=pack_no if pack_no is not None else (prev_no + 1 if prev_no >= 1 else 1),
            prev_content_hash=prev_hash,
            prev_last_data_change_ts=prev_change_ts,
            config=cfg,
            prior_history_1m=prior_hist,
            history_1m_out=hist_out,
        )
        if hist_path and hist_out:
            write_json_atomic(hist_path, hist_out)

    if pack_no is None and pkt["upstream_unchanged"] and prev_no >= 1:
        pkt["pack_no"] = prev_no
    return pkt
