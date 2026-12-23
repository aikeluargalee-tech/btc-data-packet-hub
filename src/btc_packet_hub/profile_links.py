"""Join profile bands to existing Binance zone versions at a single observation clock."""
from .timefmt import parse_iso_utc
from .profiles import DETAIL, WINDOWS
from .zones import PREFIX, boundary

LINKS = "structure.binance.overlap."
NEAR_USDT = 100.0


def join_bands(tag, anchor, start, end, levels, nodes, zones, cutoff):
    """Contacts use closed edges. Price separation is always nonnegative."""
    if end != boundary(cutoff, "1h") or any(z[5] != cutoff or z[4] > cutoff for z in zones):
        raise ValueError("unaligned_profile_or_zone")
    bands = [(kind, p, p) for kind, p in zip(("POC", "VAH", "VAL"), levels)]
    bands.extend((n[0], n[1], n[2]) for n in nodes)
    rows = []
    for kind, lo, hi in bands:
        for _, version, low, high, _, evaluated, _ in zones:
            distance = max(0.0, low-hi, lo-high)
            if distance <= NEAR_USDT:
                rows.append([tag, anchor, kind, lo, hi, start, end, version, low, high,
                             evaluated, round(distance, 2), "overlap" if not distance else "near"])
    return rows


def publish_links(put, metrics, now):
    cutoff = boundary(int(now), "15m")
    bounds = metrics[PREFIX+"bounds"]
    zones = bounds["value"]
    complete = metrics[PREFIX+"complete"]["status"]
    tags = [tag for _, tag in WINDOWS] + [
        f"anchor_{frame}_{side}" for frame in ("4h", "1d") for side in ("high", "low")]
    for tag in tags:
        key = DETAIL+tag+"."
        stats, nodes = metrics[key+"stats"], metrics[key+"nodes"]
        anchor = metrics.get(key+"anchor")
        prices = ([metrics[key+"levels"]] if anchor else
                  [metrics[f"structure.binance.{tag}_{k}_usd"] for k in ("poc", "vah", "val")])
        deps = [bounds, stats, nodes, *prices, metrics[PREFIX+"complete"]]
        if anchor:
            deps.append(anchor)
        failed = next((e for status in ("CONFLICT", "MISSING", "STALE")
                       for e in deps if e["status"] == status), None)
        error = missing = None
        timestamp = cutoff
        if failed:
            timestamp = parse_iso_utc(failed["as_of_utc"])
            reason = failed.get("reason") or failed["status"]
            if failed["status"] == "CONFLICT":
                error = reason
            elif failed is metrics[PREFIX+"complete"]:
                missing = f"partial_zone_catalogue:{failed['status']}:{reason}"
            else:
                missing = f"{failed['status']}:{reason}"
        rows = None
        if not error and not missing:
            if anchor and anchor["value"][-1] == "no_confirmed_pivot":
                rows = []
            else:
                start, end = stats["value"][1:3]
                levels = prices[0]["value"] if anchor else [p["value"] for p in prices]
                try:
                    rows = join_bands(tag, anchor["value"][2] if anchor else None, start, end,
                                      levels, nodes["value"], zones, cutoff)
                except ValueError as exc:
                    error = str(exc)
        put("structure", LINKS+tag, rows, "rows", "derived:BTCUSDT.klines(1h)+sr.zones.bounds",
            "ESTIMATED", timestamp, "closed_15m", conflict_reason=error, missing_reason=missing,
            notes=["Profile, pivot ID, kind, lower/upper USDT, profile start/end, version, zone lower/upper, "
                   "evaluation, distance USDT, relation. UTC seconds.",
                   f"Zone completeness {complete}. One-bin proximity. Shared hourly inputs are related."])
