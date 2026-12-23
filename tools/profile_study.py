"""Off-schedule Binance BTCUSDT resolution comparison. Never imported by collection."""
import argparse
import json
from pathlib import Path
from time import perf_counter, time

from btc_packet_hub.fetcher import fetch_json_with_meta
from btc_packet_hub.indicators import distribution
from btc_packet_hub.profiles import nodes
from btc_packet_hub.zones import DAY, STEP, history, interval

URL = "https://data-api.binance.vision/api/v3/klines?symbol=BTCUSDT"
PAGE = 960


def capture(end, fetch=fetch_json_with_meta):
    """One hourly and four quarter-hour pages. One bounded retry per failure."""
    start = end - 40*DAY
    data = {"start": start, "end": end, "requests": [], "k1h": [], "k15m": []}
    for frame in ("1h", "15m"):
        step = STEP[frame]
        for a in range(start, end, PAGE*step):
            b = a + PAGE*step
            url = f"{URL}&interval={frame}&startTime={a*1000}&endTime={b*1000-1}&limit={PAGE}"
            for _ in range(2):
                rows, error, digest = fetch(url, max_attempts=1)
                if not error:
                    try:
                        if (not isinstance(rows, list) or len(rows) != PAGE or
                                any(int(r[0]) != t*1000 or int(r[6]) != (t+step)*1000-1
                                    for t, r in zip(range(a,b,step), rows))):
                            error = "page_boundary_or_gap"
                    except (TypeError, KeyError, IndexError, ValueError, OverflowError):
                        error = "malformed_page"
                data["requests"].append([url, digest, error])
                if not error:
                    data["k"+frame].extend(rows)
                    break
    return data


def sample(table, frame, start, end):
    step = STEP[frame]
    bars = interval(table, start, end, step)
    if not bars:
        return {"error": "incomplete_slots"}
    t = perf_counter()
    try:
        grid = distribution(bars)
    except ValueError as exc:
        return {"error": str(exc)}
    if not grid.levels:
        return {"error": "zero_volume"}
    detail = {"bins": grid.rows(), "nodes": nodes(grid), "levels": grid.levels}
    elapsed = perf_counter()-t
    return {"count": len(bars), "price_range": [min(b.low for b in bars), max(b.high for b in bars)],
            "levels": grid.levels, "nodes": detail["nodes"], "btc": grid.input_btc,
            "residual_btc": grid.allocated_btc-grid.input_btc,
            "detail_bytes": len(json.dumps(detail,separators=(",", ":")).encode()),
            "compute_ms": elapsed*1000}


def overlap(a, b, kind):
    def indices(s):
        return {i for row in s["nodes"] if row[0] == kind
                for i in range(int(row[1]/100), int(row[2]/100))}
    x, y = indices(a), indices(b)
    return [len(x & y), len(x | y), len(x & y)/len(x | y) if x | y else None]


def study(data):
    end = data["end"]
    if end % 3600 or data["start"] != end - 40*DAY:
        raise ValueError("invalid_study_range")
    tables, _ = history(data, end)
    cases = []
    for lag in (10,5,0):
        stop = end-lag*DAY
        for days in (1,7,30):
            start = stop-days*DAY
            a,b = [sample(tables[f], f, start, stop) for f in ("1h","15m")]
            row = {"start": start, "end": stop, "days": days, "1h": a, "15m": b}
            if "error" not in a and "error" not in b:
                changes = {k:b["levels"][k]-a["levels"][k] for k in a["levels"]}
                row.update(delta_usdt=changes, delta_bins={k:v/100 for k,v in changes.items()},
                           delta_btc=b["btc"]-a["btc"],
                           node_overlap={k:overlap(a,b,k) for k in ("HVN","LVN")})
            cases.append(row)
    return {"source":URL, "requests":len(data["requests"]), "capture_seconds":data["capture_seconds"],
            "missing_fraction":sum("delta_usdt" not in row for row in cases)/len(cases),
            "missing_by_frame":{f:sum("error" in r[f] for r in cases)/len(cases) for f in ("1h","15m")},
            "direction":"15m minus 1h", "cases":cases}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--capture",type=Path)
    source.add_argument("--replay",type=Path)
    args = parser.parse_args()
    if args.capture:
        start = perf_counter()
        data = capture(int(time())//3600*3600)
        data["capture_seconds"] = perf_counter()-start
        args.capture.write_text(json.dumps(data))
    else:
        data = json.loads(args.replay.read_text())
    start = perf_counter()
    output = study(data)
    output["study_ms"] = 1000*(perf_counter()-start)
    print(json.dumps(output,allow_nan=False,indent=2))


if __name__ == "__main__":
    main()
