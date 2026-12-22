"""Direct pure-stdlib RSS/Atom news collector (zero upstream news repos)."""

from __future__ import annotations

import email.utils
import hashlib
import xml.etree.ElementTree as ET
from typing import Any

from btc_packet_hub.envelope import count_statuses, make_metric, make_spoke_health
from btc_packet_hub.fetcher import combine_digests, fetch_bytes_with_meta
from btc_packet_hub.timefmt import parse_iso_utc, to_iso_sgt, to_iso_utc


def _strip_ns(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _parse_rss_date(raw: str | None) -> float | None:
    if not raw or not raw.strip():
        return None
    s = raw.strip()
    iso_ts = parse_iso_utc(s)
    if iso_ts is not None:
        return iso_ts
    try:
        dt_obj = email.utils.parsedate_to_datetime(s)
        if dt_obj.tzinfo is None:
            return None
        return dt_obj.timestamp()
    except (TypeError, ValueError):
        return None


def _parse_feed_xml(xml_bytes: bytes, feed_meta: dict[str, str], now_ts: float) -> list[dict[str, Any]]:
    root = ET.fromstring(xml_bytes.decode("utf-8-sig", "replace"))
    items: list[dict[str, Any]] = []
    root_name = _strip_ns(root.tag).lower()

    if root_name == "rss":
        nodes = root.findall(".//item")
        for node in nodes[:25]:
            title = (node.findtext("title") or "").strip()
            link = (node.findtext("link") or "").strip() or None
            pub_raw = node.findtext("pubDate") or node.findtext("{http://purl.org/dc/elements/1.1/}date")
            pub_ts = _parse_rss_date(pub_raw)
            if not title:
                continue
            iid = f"sha256:{hashlib.sha256((feed_meta['source_id'] + '|' + (link or title)).encode('utf-8')).hexdigest()}"
            items.append(
                {
                    "item_id": iid,
                    "source_id": feed_meta["source_id"],
                    "source_tier": feed_meta["tier"],
                    "published_at_utc": to_iso_utc(pub_ts),
                    "published_at_sgt": to_iso_sgt(pub_ts),
                    "first_seen_at_utc": to_iso_utc(now_ts),
                    "title": title[:220],
                    "canonical_url": link,
                    "verification_status": "NOT_VERIFIED_BY_COLLECTOR",
                    "verbatim_upstream_text": True,
                    "_sort_ts": pub_ts or now_ts,
                    "_pub_ts": pub_ts,
                }
            )
    else:
        # Atom feed
        for entry in root.iter():
            if _strip_ns(entry.tag) != "entry":
                continue
            title = ""
            link = None
            pub_raw = None
            for ch in entry:
                nm = _strip_ns(ch.tag)
                if nm == "title" and ch.text:
                    title = ch.text.strip()
                elif nm == "link" and ch.attrib.get("href"):
                    if ch.attrib.get("rel", "alternate") == "alternate" or link is None:
                        link = ch.attrib["href"].strip()
                elif nm in ("published", "updated") and ch.text and pub_raw is None:
                    pub_raw = ch.text.strip()
            if not title:
                continue
            pub_ts = _parse_rss_date(pub_raw)
            iid = f"sha256:{hashlib.sha256((feed_meta['source_id'] + '|' + (link or title)).encode('utf-8')).hexdigest()}"
            items.append(
                {
                    "item_id": iid,
                    "source_id": feed_meta["source_id"],
                    "source_tier": feed_meta["tier"],
                    "published_at_utc": to_iso_utc(pub_ts),
                    "published_at_sgt": to_iso_sgt(pub_ts),
                    "first_seen_at_utc": to_iso_utc(now_ts),
                    "title": title[:220],
                    "canonical_url": link,
                    "verification_status": "NOT_VERIFIED_BY_COLLECTOR",
                    "verbatim_upstream_text": True,
                    "_sort_ts": pub_ts or now_ts,
                    "_pub_ts": pub_ts,
                }
            )
            if len(items) >= 25:
                break
    return items


def collect_news_rss(
    now_ts: float,
    cfg: dict[str, Any],
    *,
    raw_override: dict[str, bytes | None] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    src_cfg = cfg["sources"]["news_rss"]
    feeds = cfg.get("rss_feeds") or []
    max_age_h = float(cfg["spoke_max_age_h"]["news_rss"])
    skew_s = float(cfg.get("future_skew_s", 600.0))
    future_cutoff_s = float(cfg.get("news_future_cutoff_s", 300.0))
    recent_limit = int(cfg.get("news_recent_limit", 25))

    all_items: list[dict[str, Any]] = []
    healthy_ids: list[str] = []
    failed_ids: list[str] = []
    errors: list[str] = []
    digests: list[str | None] = []

    for f in feeds:
        sid = f["source_id"]
        if raw_override is not None:
            xml_b = raw_override.get(sid)
            err = None if xml_b is not None else "fixture_missing"
            dig = None
        else:
            xml_b, err, dig = fetch_bytes_with_meta(f["url"], timeout_s=8, max_attempts=2)
        if dig:
            digests.append(dig)
        if xml_b is None:
            failed_ids.append(sid)
            errors.append(f"{sid}:{err}")
            continue
        try:
            parsed = _parse_feed_xml(xml_b, f, now_ts)
            all_items.extend(parsed)
            healthy_ids.append(sid)
        except ET.ParseError as exc:
            failed_ids.append(sid)
            errors.append(f"{sid}:parse_error:{exc}")

    past_items: list[dict[str, Any]] = []
    future_items: list[dict[str, Any]] = []
    for it in all_items:
        pub_ts = it.pop("_pub_ts", None)
        sort_ts = it.pop("_sort_ts", now_ts)
        it["_s"] = sort_ts
        if pub_ts is not None and pub_ts > now_ts + future_cutoff_s:
            future_items.append(it)
        else:
            past_items.append(it)

    past_items.sort(key=lambda x: x["_s"], reverse=True)
    future_items.sort(key=lambda x: x["_s"])
    for it in past_items + future_items:
        it.pop("_s", None)

    recent = past_items[:recent_limit]
    t1_cnt = sum(1 for x in recent if x.get("source_tier") == "T1")
    ts_ref = now_ts if healthy_ids else None

    metrics: dict[str, dict[str, Any]] = {}
    for k, val, unit, epi in (
        ("news.rss.enabled_feeds_count", len(feeds), "count", "OBSERVED"),
        ("news.rss.healthy_feeds_count", len(healthy_ids), "count", "OBSERVED"),
        ("news.rss.failed_feeds_count", len(failed_ids), "count", "OBSERVED"),
        ("news.rss.failed_feed_ids", failed_ids, "list_ids", "OBSERVED"),
        ("news.rss.recent_item_count", len(recent), "count", "DERIVED"),
        ("news.rss.future_scheduled_count", len(future_items), "count", "DERIVED"),
        ("news.rss.t1_recent_count", t1_cnt, "count", "DERIVED"),
    ):
        metrics[k] = make_metric(
            value=val if healthy_ids or k in ("news.rss.enabled_feeds_count", "news.rss.failed_feeds_count", "news.rss.failed_feed_ids") else None,
            unit=unit,
            source=f"news_rss:{k}",
            epistemic_class=epi,
            as_of_ts=ts_ref or now_ts,
            now_ts=now_ts,
            max_age_h=max_age_h,
            future_skew_s=skew_s,
            scope="direct_public_rss",
            cadence="news_cycle",
            missing_reason="all_rss_feeds_failed" if not healthy_ids and k not in ("news.rss.enabled_feeds_count", "news.rss.failed_feeds_count", "news.rss.failed_feed_ids") else None,
        )

    counts = count_statuses(metrics)
    if not healthy_ids and feeds:
        status = "OFFLINE"
    elif failed_ids:
        status = "DEGRADED"
    else:
        status = "OK"

    health = make_spoke_health(
        spoke_id="news_rss",
        name=src_cfg["name"],
        enabled=True,
        required=bool(src_cfg.get("required", False)),
        status=status,
        fetch_error="; ".join(errors) if errors else None,
        urls=src_cfg["urls"],
        upstream_schema_version="direct_rss_atom_v1",
        built_ts=now_ts if healthy_ids else None,
        now_ts=now_ts,
        max_age_h=max_age_h,
        upstream_complete=(status == "OK"),
        upstream_gaps=failed_ids,
        payload_sha256=combine_digests(digests),
        metrics_counts=counts,
        reasons=errors,
    )
    return health, {
        "metrics": metrics,
        "recent_items": recent,
        "scheduled_future_items": future_items,
    }
