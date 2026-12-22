"""Adapter for P17 (btc-coinglass-snapshot data/latest.json). Strictly unblended from P02."""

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

# Explicit mapping fixing P17's two unit:null slugs and preserving clean canonical names.
P17_SLUG_MAP: dict[str, tuple[str, str]] = {
    "bitcoin-miner-outflows": ("miner_outflows_btc", "BTC"),
    "bitcoin-miner-inflows": ("miner_inflows_btc", "BTC"),
    "bitcoin-miner-netflow": ("miner_netflow_btc", "BTC"),
    "bitcoin-total-miner-exchange-inflows": ("total_miner_exchange_inflows_btc", "BTC"),
    "bitcoin-exchange-netflow-all-exchanges": ("exchange_netflow_all_btc", "BTC"),
    "bitcoin-total-exchange-inflows": ("total_exchange_inflows_btc", "BTC"),
    "bitcoin-total-exchange-outflows": ("total_exchange_outflows_btc", "BTC"),
    "bitcoin-whale-exchange-deposit-volume": ("whale_exchange_deposit_btc", "BTC"),
    "bitcoin-whale-exchange-withdrawal-volume": ("whale_exchange_withdrawal_btc", "BTC"),
    "bitcoin-share-of-onchain-volume-in-profit": ("share_volume_in_profit_ratio", "ratio"),
    "bitcoin-onchain-volume-moved-at-loss": ("volume_moved_at_loss_btc", "BTC"),
    "bitcoin-entity-adjusted-sth-transfer-volume-at-loss": ("sth_transfer_volume_at_loss_btc", "BTC"),
    "bitcoin-long-term-holder-loss-exchange-inflows": ("lth_loss_exchange_inflows_btc", "BTC"),
    "bitcoin-total-onchain-transfer-volume": ("total_transfer_volume_btc", "BTC"),
    "bitcoin-on-chain-transfer-count": ("transfer_count", "count"),
}


def normalize_p17(
    payload: dict[str, Any] | None,
    fetch_error: str | None,
    now_ts: float,
    cfg: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, dict[str, dict[str, Any]]]]:
    src_cfg = cfg["sources"]["p17"]
    max_age_h = float(cfg["spoke_max_age_h"]["p17"])
    m_ages = cfg["metric_max_age_h"]
    skew_s = float(cfg.get("future_skew_s", 600.0))

    sections: dict[str, dict[str, dict[str, Any]]] = {
        "spot_flow": {},
        "derivs": {},
        "onchain": {},
        "flows": {},
        "macro": {},
    }

    p = payload if isinstance(payload, dict) else {}
    snap = p.get("snapshot") if isinstance(p.get("snapshot"), dict) else {}
    snap_raw = p.get("snapshot_raw") if isinstance(p.get("snapshot_raw"), dict) else {}
    health_raw = p.get("health") if isinstance(p.get("health"), dict) else {}

    built_ts = parse_iso_utc(p.get("generated")) or parse_iso_utc(snap.get("run_ts"))
    src_ts = epoch_seconds(snap.get("src_ts"), allow_ms=True) or built_ts
    offline_reason = f"spoke_offline:{fetch_error or 'latest_json_unavailable'}"

    spoke_stale = False
    reasons: list[str] = []
    secondary: list[str] = []
    if payload is None:
        reasons.append(fetch_error or "data/latest.json unavailable")
    else:
        if built_ts is None:
            spoke_stale = True
            reasons.append("missing_generated_ts")
        elif built_ts > now_ts + skew_s:
            spoke_stale = True
            reasons.append("generated_ts_in_future")
        elif (now_ts - built_ts) / 3600.0 > max_age_h:
            spoke_stale = True
            reasons.append(f"built_age_{(now_ts - built_ts) / 3600.0:.2f}h_exceeds_{max_age_h:.1f}h")

    failed_raw = health_raw.get("metrics_failed") if isinstance(health_raw.get("metrics_failed"), list) else []
    failed_slugs = [
        (x.get("slug") if isinstance(x, dict) else str(x)).strip()
        for x in failed_raw
        if (isinstance(x, dict) and x.get("slug")) or (isinstance(x, str) and x.strip())
    ]
    overview_ok = health_raw.get("overview_ok") if isinstance(health_raw.get("overview_ok"), bool) else None
    m_ok = int(health_raw["metrics_ok"]) if is_finite_number(health_raw.get("metrics_ok")) else None
    m_tot = int(health_raw["metrics_total"]) if is_finite_number(health_raw.get("metrics_total")) else None
    if payload is not None:
        if overview_ok is False:
            reasons.append("overview_ok_false")
        if failed_slugs:
            reasons.append(f"failed_metrics:{','.join(failed_slugs)}")
        elif m_ok is not None and m_tot is not None and m_ok < m_tot:
            reasons.append(f"partial_metrics:{m_ok}/{m_tot}")

    def put(
        sec: str,
        key: str,
        val: Any,
        unit: str,
        up_path: str,
        epi: str,
        ts: float | None,
        cadence: str,
        *,
        scope: str | None = None,
        inherit_spoke_stale: bool = False,
        notes: list[str] | None = None,
        missing_reason: str | None = None,
    ) -> None:
        mr = offline_reason if payload is None else missing_reason
        sections[sec][key] = make_metric(
            value=val,
            unit=unit,
            source=f"p17:{up_path}",
            epistemic_class=epi,
            as_of_ts=ts,
            now_ts=now_ts,
            max_age_h=float(m_ages[cadence]),
            future_skew_s=skew_s,
            scope=scope,
            cadence=cadence,
            spoke_stale=(spoke_stale and inherit_spoke_stale and payload is not None),
            missing_reason=mr,
            notes=notes,
        )

    # --- SPOT FLOW (P17 Binance ref + market totals) ---
    spot_scope = "binance_btcusdt"
    for fld, kname, unit, epi, sc in (
        ("price", "price_usd", "USD", "OBSERVED", spot_scope),
        ("price_chg_24h", "price_chg_24h_pct", "pct", "DERIVED", spot_scope),
        ("high_24h", "high_24h_usd", "USD", "OBSERVED", spot_scope),
        ("low_24h", "low_24h_usd", "USD", "OBSERVED", spot_scope),
        ("market_cap", "market_cap_usd", "USD", "DERIVED", "btc_global"),
        ("fdv", "fdv_usd", "USD", "DERIVED", "btc_global"),
        ("circ_supply", "circ_supply_btc", "BTC", "OBSERVED", "btc_global"),
        ("spot_vol", "spot_vol_24h_usd", "USD", "OBSERVED", "btc_all_venues"),
        ("spot_vol_chg_24h", "spot_vol_chg_24h_pct", "pct", "DERIVED", "btc_all_venues"),
        ("spot_net_24h", "spot_net_24h_usd", "USD", "OBSERVED", "btc_all_venues"),
        ("ath", "ath_usd", "USD", "OBSERVED", "btc_global"),
        ("ma200", "ma200_usd", "USD", "DERIVED", spot_scope),
        ("ma200_dist_pct", "ma200_dist_pct", "pct", "DERIVED", spot_scope),
        ("vol30", "vol30_pct", "pct", "DERIVED", spot_scope),
        ("perf_1h", "perf_1h_pct", "pct", "DERIVED", spot_scope),
        ("perf_4h", "perf_4h_pct", "pct", "DERIVED", spot_scope),
        ("perf_7d", "perf_7d_pct", "pct", "DERIVED", spot_scope),
        ("perf_30d", "perf_30d_pct", "pct", "DERIVED", spot_scope),
        ("perf_90d", "perf_90d_pct", "pct", "DERIVED", spot_scope),
        ("perf_ytd", "perf_ytd_pct", "pct", "DERIVED", spot_scope),
        ("perf_1y", "perf_1y_pct", "pct", "DERIVED", spot_scope),
    ):
        put("spot_flow", f"spot_flow.p17.{kname}", num_or_none(snap.get(fld)), unit, f"snapshot.{fld}", epi, src_ts, "hourly", scope=sc, inherit_spoke_stale=True)

    # --- DERIVS (btc_all_venues; snapshot.regime intentionally omitted for neutrality) ---
    dv_scope = "btc_all_venues"
    for fld, kname, unit, epi, notes in (
        ("oi", "oi_usd", "USD", "OBSERVED", None),
        ("oi_chg_24h", "oi_chg_24h_pct", "pct", "DERIVED", None),
        ("oi_mcap_pct", "oi_mcap_percentile", "percentile_0_100", "DERIVED", ["upstream_key_oi_mcap_pct_is_percentile"]),
        ("funding_rate", "funding_8h_pct", "pct", "OBSERVED", ["unit_verified_pct_per_8h"]),
        ("funding_ann", "funding_ann_pct", "pct", "DERIVED", None),
        ("funding_interval_h", "funding_interval_h", "hours", "OBSERVED", None),
        ("fut_vol", "fut_vol_24h_usd", "USD", "OBSERVED", None),
        ("fut_vol_chg_24h", "fut_vol_chg_24h_pct", "pct", "DERIVED", None),
        ("fut_spot_vol_ratio", "fut_spot_vol_ratio", "ratio", "DERIVED", None),
        ("liq_total_24h", "liq_total_24h_usd", "USD", "ESTIMATED", None),
        ("liq_long_24h", "liq_long_24h_usd", "USD", "ESTIMATED", None),
        ("liq_short_24h", "liq_short_24h_usd", "USD", "ESTIMATED", None),
        ("liq_short_share", "liq_short_share_pct", "pct", "DERIVED", None),
        ("fut_net_24h", "fut_net_24h_usd", "USD", "OBSERVED", None),
        ("taker_ratio", "taker_ratio", "ratio", "DERIVED", None),
        ("taker_buy_pct", "taker_buy_pct", "pct", "OBSERVED", None),
    ):
        put("derivs", f"derivs.p17.{kname}", num_or_none(snap.get(fld)), unit, f"snapshot.{fld}", epi, src_ts, "hourly", scope=dv_scope, inherit_spoke_stale=True, notes=notes)

    # --- FLOWS (separate etfNetFlow vs etfNetFlowRep!) ---
    etf_val = num_or_none(snap.get("etf_net_flow_usd"))
    etf_date_ts = parse_iso_utc(snap.get("etf_date")) if snap.get("etf_date") else None
    put(
        "flows",
        "flows.p17.etf_netflow_1d_usd",
        etf_val,
        "USD",
        "snapshot.etf_net_flow_usd",
        "OBSERVED",
        etf_date_ts or src_ts,
        "tradfi_bday",
        scope="us_spot_btc_etf_coinglass",
        missing_reason="coinglass_etfNetFlow_null" if (payload is not None and etf_val is None) else None,
    )
    etf_rep = snap_raw.get("etfNetFlowRep") if isinstance(snap_raw.get("etfNetFlowRep"), dict) else {}
    etf_rep_ts = parse_iso_utc(etf_rep.get("date"))
    put(
        "flows",
        "flows.p17.etf_netflow_reported_1d_usd",
        num_or_none(etf_rep.get("usd")),
        "USD",
        "snapshot_raw.etfNetFlowRep.usd",
        "ESTIMATED",
        etf_rep_ts,
        "tradfi_bday",
        scope="us_spot_btc_etf_coinglass_reported",
        notes=["upstream_reported_etfNetFlowRep"],
    )

    # --- MACRO (numeric Fear & Greed, separate from P02) ---
    fg_raw = num_or_none(snap.get("fear_greed"))
    put(
        "macro",
        "macro.p17.fear_greed_index",
        int(fg_raw) if (fg_raw is not None and is_finite_number(fg_raw)) else None,
        "index_0_100",
        "snapshot.fear_greed",
        "ESTIMATED",
        src_ts,
        "onchain_daily",
        scope="coinglass_fg",
    )

    # --- ON-CHAIN (15 CoinGlass slugs + 1Y percentile siblings) ---
    by_slug: dict[str, dict[str, Any]] = {}
    for item in p.get("metrics") or []:
        if isinstance(item, dict) and isinstance(item.get("slug"), str):
            by_slug[item["slug"].strip()] = item

    for slug, (short_name, canonical_unit) in P17_SLUG_MAP.items():
        row = by_slug.get(slug)
        if row is None:
            mr = offline_reason if payload is None else ("slug_failed_upstream" if slug in failed_slugs else "slug_absent")
            put("onchain", f"onchain.p17.{short_name}", None, canonical_unit, f"metrics[{slug}].value", "OBSERVED", None, "onchain_daily", scope="coinglass_onchain", missing_reason=mr)
            put("onchain", f"onchain.p17.{short_name}_pctl_1y", None, "percentile_0_100", f"metrics[{slug}].pct_recent", "DERIVED", None, "onchain_daily", scope="coinglass_onchain", missing_reason=mr)
            continue
        data_ts = epoch_seconds(row.get("data_ts"), allow_ms=True)
        notes = ["provider_last_point_may_revise"]
        if row.get("unit") is None:
            notes.append(f"unit_inferred:{canonical_unit}")
        put("onchain", f"onchain.p17.{short_name}", num_or_none(row.get("value")), canonical_unit, f"metrics[{slug}].value", "OBSERVED", data_ts, "onchain_daily", scope="coinglass_onchain", notes=notes)
        put("onchain", f"onchain.p17.{short_name}_pctl_1y", num_or_none(row.get("pct_recent")), "percentile_0_100", f"metrics[{slug}].pct_recent", "DERIVED", data_ts, "onchain_daily", scope="coinglass_onchain", notes=notes)

    all_metrics: dict[str, dict[str, Any]] = {}
    for sec_d in sections.values():
        all_metrics.update(sec_d)
    counts = count_statuses(all_metrics)

    partial = bool(overview_ok is False or failed_slugs or (m_ok is not None and m_tot is not None and m_ok < m_tot))
    upstream_complete: bool | None = None
    if payload is not None:
        upstream_complete = not partial

    if payload is None:
        spoke_status = "OFFLINE"
    elif spoke_stale:
        spoke_status = "STALE"
        if partial:
            secondary.append("DEGRADED")
    elif partial:
        spoke_status = "DEGRADED"
    else:
        spoke_status = "OK"

    health = make_spoke_health(
        spoke_id="p17",
        name=src_cfg["name"],
        enabled=True,
        required=bool(src_cfg.get("required", True)),
        status=spoke_status,
        secondary_statuses=secondary,
        fetch_error=fetch_error,
        urls=[src_cfg["latest_url"]],
        upstream_schema_version="1.0",
        upstream_version_or_batch=int(p["batch"]) if is_finite_number(p.get("batch")) else None,
        built_ts=built_ts,
        now_ts=now_ts,
        max_age_h=max_age_h,
        upstream_complete=upstream_complete,
        upstream_gaps=failed_slugs,
        metrics_counts=counts,
        reasons=reasons,
    )
    return health, sections
