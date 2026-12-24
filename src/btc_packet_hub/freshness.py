"""Read-time projection. Never rewrite or rehash the saved snapshot."""
import time
from .normalize import load_contract
from .timefmt import parse_iso_utc, to_iso_utc, to_iso_sgt


def current(packet, now=None):
    now = time.time() if now is None else now
    config = load_contract()
    metrics, spokes, expired = {}, {}, []
    required = {k for k, v in config["sources"].items() if v["required"]}

    def clock(row, field, limit):
        observed = parse_iso_utc(row.get(field))
        end = observed + limit * 3600 if observed is not None and limit is not None else None
        status = row.get("status")
        if status == "OK":
            if end is None:
                status = "MISSING"
            elif observed > now + (0 if row.get("cadence") == "ck_model" else config["future_skew_s"]):
                status = "CONFLICT"
            elif now > end:
                status = "STALE"
        return dict(status=status, age_h=round((now-observed)/3600, 4) if observed is not None else None,
                    observed_utc=row.get(field), observed_sgt=to_iso_sgt(observed),
                    expires_utc=to_iso_utc(end), expires_sgt=to_iso_sgt(end))

    for sid, sp in packet["spokes"].items():
        item = clock(sp, "built_at_utc", sp.get("max_age_h"))
        spokes[sid] = item
        if sid in required and item["status"] != "OK":
            expired.append(sid)
    for section, body in packet["sections"].items():
        for k, e in (body["metrics"] if section == "news" else body).items():
            sid = e["source"].split(":")[0]
            item = clock(e, "as_of_utc", config["metric_max_age_h"].get(e.get("cadence")))
            if e.get("value") is None and item["status"] == "OK":
                item["status"] = "MISSING"
            metrics[k] = item
            if sid in required and (item["status"] == "STALE" or
                                    (e["status"] == "OK" and item["status"] != "OK")):
                expired.append(k)
    status = packet["hub_status"]
    return dict(cross_checks_basis="at_build_only",
                hub_status="DEGRADED" if expired and status == "OK" else status,
                complete=bool(packet["complete"] and not expired), required_issues=expired,
                checked_utc=to_iso_utc(now), checked_sgt=to_iso_sgt(now),
                collection_utc=packet["generated_at_utc"], collection_sgt=packet["generated_at_sgt"],
                spokes=spokes, metrics=metrics)
