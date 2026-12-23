"""Closed-clock checks through the packet builder and its replay constructor."""
import copy
import json
from datetime import datetime, timezone

import pytest

from conftest import NOW_TS
from test_collectors import _build
from btc_packet_hub.zones import (
    DAY, WEEK, PREFIX, STEP, Point, boundary, changes, cluster, context, history,
    previous_month, rank, snapshot,
)
from btc_packet_hub.mcp_server import PacketService


def stamp(s):
    return int(datetime.fromisoformat(s).replace(tzinfo=timezone.utc).timestamp())


def candles(end, n, step=3600):
    return [[t*1000, 1000, 1020, 980, 1000, 5, (t+step)*1000-1, 5000, 10, 2]
            for t in range(end-n*step, end, step)]


def make_raw():
    raw = {"ticker": {"price": 1000}}
    for frame, count in (("1h", 730), ("15m", 96), ("4h", 80), ("1d", 240)):
        raw["k"+frame] = candles(boundary(int(NOW_TS), frame), count, STEP[frame])
    return raw


def fields(bundle):
    packet = _build(bundle)
    return {k[len(PREFIX):]: v for k, v in packet["sections"]["structure"].items()
            if k.startswith(PREFIX)}


def at(raw, cutoff=NOW_TS):
    tables, _ = history(raw, int(cutoff))
    return snapshot(tables, int(cutoff))


def test_monday_and_months():
    monday = stamp("2024-04-01")
    raw = {"k1d": candles(monday, 100, DAY)}
    raw["k1d"][-1][2] = 1310
    assert boundary(monday-1, "1w") == monday-WEEK
    assert boundary(monday, "1w") == monday
    assert previous_month(monday-1) == (stamp("2024-02-01"), stamp("2024-03-01"))
    assert previous_month(monday) == (stamp("2024-03-01"), monday)
    assert previous_month(stamp("2025-01-01")) == (stamp("2024-12-01"), stamp("2025-01-01"))
    before = at(raw, monday-1)
    assert not any(p.price == 1310 for p in before.points)
    points = at(raw, monday).points
    assert {(p.frame, p.method, p.ready) for p in points if p.price == 1310} >= {
        ("1w", "previous_high", monday), ("1d", "month_high", monday)}
    del raw["k1d"][-3]
    state = at(raw, monday)
    assert {"1d/month", "1w/previous"} <= set(state.missing)
    assert not any(p.frame == "1d" and p.method == "month_high" for p in state.points)


@pytest.mark.parametrize("frame", ["15m", "1h", "4h", "1d", "1w"])
def test_tied_centres_and_exclusive_clock(frame):
    end, step = stamp("2026-12-21"), STEP[frame]
    source = frame if frame != "1w" else "1d"
    count = 100 if frame != "1w" else 210
    rows = candles(end, count, STEP[source])
    stride = 7 if frame == "1w" else 1
    rows[-4*stride][2] = rows[-5*stride][2] = 1200
    raw = {"k"+source: rows}
    def highs(s):
        return [p for p in s.points if p.frame == frame and p.method == "pivot_high" and p.price == 1200]
    assert [p.origin for p in highs(at(raw, end-0.001))] == [end-5*step]
    confirmed = highs(at(raw, end))
    assert [p.ready for p in confirmed] == [end-step, end]
    assert len({p.key for p in confirmed}) == 2


def test_full_replay_and_future_invariance():
    raw = make_raw()
    cutoff = int(NOW_TS) - 3600
    expected = at(raw, cutoff)
    for frame in ("1h", "15m"):
        raw["k"+frame][-1][2] = 8000
        raw["k"+frame][-1][5] = 99999
    tables, _ = history(raw, int(NOW_TS))
    assert snapshot(tables, cutoff) == expected
    assert at(raw, cutoff) == expected
    assert at(raw) != expected


def test_complete_volume_and_anchor_loss(primary_bundle):
    raw = primary_bundle["binance_spot"] = make_raw()
    rows = raw["k1h"]
    # Rising highs after a single confirmed local maximum, then a gap.
    for i, row in enumerate(rows[-20:]):
        row[2] = 1030+i
    rows[-12][2] = 1500
    state = at(raw)
    assert not state.missing
    anchor = state.anchors[0]
    assert anchor[3] == rows[-12][0] // 1000
    assert anchor[4] == anchor[3] + 4*3600
    assert any(p.method == "anchored_high" for p in state.points)
    del rows[-5]
    state = at(raw)
    assert state.anchors[0][2] == anchor[2]
    assert "anchored_high" in state.missing
    assert not any(p.method.startswith("vp") or p.method == "anchored_high" for p in state.points)
    m = fields(primary_bundle)
    assert m["anchor_high"]["status"] == "MISSING"
    assert m["bounds"]["value"] is None


def test_partial_profile_and_exact_rolling_inputs():
    raw = make_raw()
    raw["k1h"] = raw["k1h"][-719:]
    state = at(raw)
    assert "vp720" in state.missing and "vwap720" in state.missing
    assert not any(p.method.startswith("vp720") for p in state.points)
    prices = {p.method: p.price for p in state.points}
    assert prices["vwap168"] == 1000
    assert prices["vp24_poc"] == 950
    assert prices["vp24_val"] == 900
    assert prices["vp24_vah"] == 1100
    for row in raw["k1h"][-24:]:
        row[5] = 0
    assert "vp24" in at(raw).missing


def test_non_chaining_distance_and_inclusive_edges():
    points = [Point("1h", "high", px, i, i, i+1, i+1) for i, px in enumerate((100, 110, 120, 180))]
    assert [[p.price for p in group] for group in cluster(points, 10)] == [[100, 110], [120], [180]]
    zones = [["a", "x", 100, 110], ["b", "y", 120, 120], ["c", "z", 180, 180]]
    for spot in (100, 110):
        assert rank(zones, spot)["inside"] == [["x", 0]]
    assert rank(zones, 115) == {"above": [["y", 5], ["z", 65]], "below": [["x", 5]], "inside": []}
    assert rank(zones, 200)["below"] == [["z", 20], ["y", 80], ["x", 90]]


def test_prior_range_and_frozen_context():
    raw = make_raw()
    raw["k4h"][-1][2] = 1400
    raw["k15m"][-1][2] = 1900
    tables, _ = history(raw, int(NOW_TS))
    state = snapshot(tables, NOW_TS)
    prices = {p.method: p.price for p in state.points if p.frame == "4h"}
    for count in (20, 60):
        assert prices[f"range{count}_high"] == 1400
        assert prices[f"prior_range{count}_high"] == 1020
    t = int(NOW_TS) - 900
    frozen = snapshot(tables, t)
    hits = context(tables["15m"][t], frozen.zones, "15m")
    assert hits and all(r[1] == t and r[3] < 1900 for r in hits)
    assert changes([["a", "old", 1, 2, 0, 0, ["p"]]],
                   [["b", "new", 1, 3, 0, 1, ["p", "q"]]]) == [["new", "old", 1, 2, 1, 3]]


def test_live_independence_and_service(primary_bundle, tmp_path):
    raw = primary_bundle["binance_spot"] = make_raw()
    a = fields(primary_bundle)
    assert a["complete"]["status"] == "OK"
    raw["ticker"]["price"] = 2000
    b = fields(primary_bundle)
    assert {k for k in a if a[k] != b[k]} <= {"above", "inside", "below"}
    assert a["above"] != b["above"]
    packet = _build(primary_bundle)
    path = tmp_path / "z.json"
    path.write_text(json.dumps(packet, allow_nan=False))
    svc = PacketService(path, allow_dir=tmp_path)
    assert svc.list_metrics(prefix=PREFIX)["count"] == len(a)
    assert svc.get_snapshot("structure")["data"][PREFIX+"bounds"] == a["bounds"]
    raw["ticker"] = {}
    c = fields(primary_bundle)
    assert c["above"]["status"] == "MISSING" and c["bounds"] == a["bounds"]


@pytest.mark.parametrize("problem", ["duplicate", "invalid", "stale", "gap"])
def test_slot_quality(primary_bundle, problem):
    raw = primary_bundle["binance_spot"] = make_raw()
    if problem == "duplicate":
        raw["k1h"].append(copy.copy(raw["k1h"][-20]))
        raw["k1h"][-1][5] = 123456
    elif problem == "invalid":
        raw["k1h"][-10][2] = "inf"
    elif problem == "stale":
        del raw["k1h"][-8:]
    else:
        del raw["k1h"][-20]
    metrics = fields(primary_bundle)
    assert metrics["complete"]["status"] == ("CONFLICT" if problem in ("invalid", "duplicate") else "MISSING")
    assert metrics["history_1d"]["status"] == "OK"
    assert "vp24" in metrics["missing"]["value"]


@pytest.mark.parametrize("height,expected", [(1, 5), (20, 10), (800, 250)])
def test_atr_limits_and_rolling_membership(height, expected):
    raw = make_raw()
    for row in raw["k1h"][-15:]:
        row[2:4] = [1000+height, 1000-height]
    state = at(raw)
    assert state.volatility[:2] == [height*2, expected]
    assert all(z[3] - z[2] <= expected + 1e-9 for z in state.zones)
    assert all(p.ready <= NOW_TS for p in state.points)
    assert all(z[4] <= z[5] <= NOW_TS for z in state.zones)


def test_no_anchor_and_no_reference_substitution():
    raw = make_raw()
    for i, row in enumerate(raw["k1h"][-72:]):
        row[2:4] = [1020+i, 980-i]
    state = at(raw)
    assert state.anchors == [["high", "no_confirmed_pivot"], ["low", "no_confirmed_pivot"]]
    assert not any(p.method.startswith("anchored") for p in state.points)
    assert not state.missing


def test_contributors_and_complete_profile_requirement(primary_bundle):
    raw = primary_bundle["binance_spot"] = make_raw()
    raw["k1h"] = raw["k1h"][-170:]
    packet = _build(primary_bundle)
    metrics = packet["sections"]["structure"]
    assert metrics["structure.binance.vp30d_poc_usd"]["value"] is None
    assert metrics["structure.binance.vp7d_poc_usd"]["value"] == 950
    assert "vp720" in metrics[PREFIX+"missing"]["value"]
    ids = [p[0] for p in metrics[PREFIX+"points"]["value"]]
    assert len(ids) == len(set(ids))
    assert sorted(ids) == sorted(k for z in metrics[PREFIX+"bounds"]["value"] for k in z[-1])
