"""Direct Bitcoin network collector: mempool.space + blockstream.info dual tip canary."""

from __future__ import annotations

from typing import Any

from btc_packet_hub.envelope import count_statuses, make_metric, make_spoke_health
from btc_packet_hub.fetcher import combine_digests, fetch_bytes_with_meta, fetch_json_with_meta
from btc_packet_hub.timefmt import int_or_none, num_or_none, to_iso_utc


def collect_bitcoin_network(
    now_ts: float,
    cfg: dict[str, Any],
    *,
    raw_override: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    src_cfg = cfg["sources"]["bitcoin_network"]
    max_age_h = float(cfg["spoke_max_age_h"]["bitcoin_network"])
    m_ages = cfg["metric_max_age_h"]
    skew_s = float(cfg.get("future_skew_s", 600.0))

    raw: dict[str, Any] = {}
    errors: list[str] = []
    digests: list[str | None] = []

    if raw_override is not None:
        raw = raw_override
    else:
        for k, url in (
            ("fees", "https://mempool.space/api/v1/fees/recommended"),
            ("mempool", "https://mempool.space/api/mempool"),
            ("diff", "https://mempool.space/api/v1/difficulty-adjustment"),
            ("hashrate", "https://mempool.space/api/v1/mining/hashrate/1m"),
        ):
            data, err, dig = fetch_json_with_meta(url)
            raw[k] = data
            if dig:
                digests.append(dig)
            if err:
                errors.append(f"{k}:{err}")
        for k, url in (
            ("mp_height", "https://mempool.space/api/blocks/tip/height"),
            ("mp_hash", "https://mempool.space/api/blocks/tip/hash"),
            ("bs_height", "https://blockstream.info/api/blocks/tip/height"),
            ("bs_hash", "https://blockstream.info/api/blocks/tip/hash"),
        ):
            b, err, dig = fetch_bytes_with_meta(url)
            raw[k] = b.decode("utf-8", "replace").strip() if b is not None else None
            if dig:
                digests.append(dig)
            if err:
                errors.append(f"{k}:{err}")

    bucket: dict[str, dict[str, Any]] = {}

    def put(
        key: str,
        val: Any,
        unit: str,
        up_path: str,
        epi: str,
        ts: float | None,
        *,
        scope: str = "bitcoin_mainnet",
        conflict_reason: str | None = None,
    ) -> None:
        bucket[key] = make_metric(
            value=val,
            unit=unit,
            source=f"bitcoin_network:{up_path}",
            epistemic_class=epi,
            as_of_ts=ts,
            now_ts=now_ts,
            max_age_h=float(m_ages["live_snapshot"]),
            future_skew_s=skew_s,
            scope=scope,
            cadence="live_snapshot",
            conflict_reason=conflict_reason,
        )

    fees = raw.get("fees") if isinstance(raw.get("fees"), dict) else {}
    fees_ts = now_ts if fees else None
    for api_k, m_k in (
        ("fastestFee", "fee_fastest_sat_vb"),
        ("halfHourFee", "fee_half_hour_sat_vb"),
        ("hourFee", "fee_hour_sat_vb"),
        ("economyFee", "fee_economy_sat_vb"),
        ("minimumFee", "fee_minimum_sat_vb"),
    ):
        put(f"network.mempool.{m_k}", num_or_none(fees.get(api_k)), "sat_vb", f"mempool.fees.{api_k}", "OBSERVED", fees_ts)

    mp = raw.get("mempool") if isinstance(raw.get("mempool"), dict) else {}
    mp_ts = now_ts if mp else None
    vsize_b = num_or_none(mp.get("vsize"))
    fee_sat = num_or_none(mp.get("total_fee"))
    put("network.mempool.mempool_tx_count", int_or_none(mp.get("count")), "count", "mempool.count", "OBSERVED", mp_ts)
    put("network.mempool.mempool_vsize_mb", round(vsize_b / 1e6, 2) if vsize_b is not None else None, "mb", "mempool.vsize/1e6", "OBSERVED", mp_ts)
    put("network.mempool.mempool_total_fee_btc", round(fee_sat / 1e8, 4) if fee_sat is not None else None, "BTC", "mempool.total_fee/1e8", "OBSERVED", mp_ts)

    diff = raw.get("diff") if isinstance(raw.get("diff"), dict) else {}
    diff_ts = now_ts if diff else None
    retarget_ms = num_or_none(diff.get("estimatedRetargetDate"))
    retarget_iso = to_iso_utc(retarget_ms / 1000.0) if (retarget_ms and retarget_ms > 1e11) else None
    avg_bt_ms = num_or_none(diff.get("timeAvg"))
    put("network.mempool.difficulty_progress_pct", round(num_or_none(diff.get("progressPercent")), 2) if num_or_none(diff.get("progressPercent")) is not None else None, "pct", "mempool.difficulty.progressPercent", "DERIVED", diff_ts)
    put("network.mempool.difficulty_est_change_pct", round(num_or_none(diff.get("difficultyChange")), 2) if num_or_none(diff.get("difficultyChange")) is not None else None, "pct", "mempool.difficulty.difficultyChange", "ESTIMATED", diff_ts)
    put("network.mempool.difficulty_remaining_blocks", int_or_none(diff.get("remainingBlocks")), "blocks", "mempool.difficulty.remainingBlocks", "OBSERVED", diff_ts)
    put("network.mempool.difficulty_retarget_eta_utc", retarget_iso, "iso_utc", "mempool.difficulty.estimatedRetargetDate", "ESTIMATED", diff_ts)
    put("network.mempool.avg_block_time_sec", round(avg_bt_ms / 1000.0, 1) if avg_bt_ms is not None else None, "sec", "mempool.difficulty.timeAvg/1000", "DERIVED", diff_ts)

    hr = raw.get("hashrate") if isinstance(raw.get("hashrate"), dict) else {}
    hr_val = num_or_none(hr.get("currentHashrate"))
    hr_eh = round(hr_val / 1e18, 2) if hr_val is not None else None
    put("network.mempool.hashrate_eh_s", hr_eh, "eh_s", "mempool.hashrate.currentHashrate/1e18", "ESTIMATED", now_ts if hr_eh is not None else None)

    def _int_str(v: Any) -> int | None:
        try:
            return int(str(v).strip())
        except (TypeError, ValueError):
            return None

    mp_h = _int_str(raw.get("mp_height"))
    bs_h = _int_str(raw.get("bs_height"))
    mp_hash = str(raw.get("mp_hash") or "").strip() or None
    bs_hash = str(raw.get("bs_hash") or "").strip() or None

    h_diff = abs(mp_h - bs_h) if (mp_h is not None and bs_h is not None) else None
    hashes_match = (mp_hash == bs_hash) if (mp_hash and bs_hash) else None
    split_alert: bool | None = None
    if h_diff is not None and hashes_match is not None:
        split_alert = bool(h_diff >= 2 or (h_diff == 0 and not hashes_match))

    tip_conflict = "tip_divergence_mempool_vs_blockstream" if split_alert is True else None
    tip_ts = now_ts if (mp_h is not None or bs_h is not None) else None
    put("network.canary.tip_mempool_height", mp_h, "block_height", "mempool.tip.height", "OBSERVED", now_ts if mp_h is not None else None, scope="mempool_space", conflict_reason=tip_conflict)
    put("network.canary.tip_blockstream_height", bs_h, "block_height", "blockstream.tip.height", "OBSERVED", now_ts if bs_h is not None else None, scope="blockstream_info", conflict_reason=tip_conflict)
    put("network.canary.tip_height_diff", h_diff, "blocks", "derived:abs(mp_h-bs_h)", "DERIVED", tip_ts, conflict_reason=tip_conflict)
    put("network.canary.tip_hashes_match", hashes_match, "flag", "derived:mp_hash==bs_hash", "DERIVED", tip_ts, conflict_reason=tip_conflict)
    put("network.canary.tip_split_alert", split_alert, "flag", "derived:tip_split_alert", "DERIVED", tip_ts, conflict_reason=tip_conflict)

    counts = count_statuses(bucket)
    if not fees and mp_h is None and bs_h is None:
        status = "OFFLINE"
    elif errors or split_alert:
        status = "DEGRADED"
    else:
        status = "OK"

    health = make_spoke_health(
        spoke_id="bitcoin_network",
        name=src_cfg["name"],
        enabled=True,
        required=bool(src_cfg.get("required", True)),
        status=status,
        fetch_error="; ".join(errors) if errors else None,
        urls=src_cfg["urls"],
        upstream_schema_version="mempool_blockstream_v1",
        upstream_version_or_batch=mp_h,
        built_ts=now_ts if status != "OFFLINE" else None,
        now_ts=now_ts,
        max_age_h=max_age_h,
        upstream_complete=(status == "OK"),
        upstream_gaps=errors,
        payload_sha256=combine_digests(digests),
        metrics_counts=counts,
        reasons=errors,
    )
    return health, bucket
