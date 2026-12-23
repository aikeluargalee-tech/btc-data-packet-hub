"""Synthetic bars matching three recorded prices only. Run through the full builder."""
import json

import pytest

from btc_packet_hub.mcp_server import PacketService
from test_collectors import _build

SR = "structure.binance.sr."


def sample(bundle, spot=49092.60):
    raw = bundle["binance_spot"]
    raw["ticker"]["price"] = spot
    bars = raw["k1h"] = raw["k1h"][-73:]
    for row in bars:
        row[1:5] = [48000, 48100, 47900, 48042.62]
    for index, high, low in [(-30, 48200, 47800), (-10, 48253.04, 47700)]:
        bars[index][2:4] = [high, low]
    return bars


def read(bundle, frame="h1"):
    prefix = SR + frame + "."
    return {k[len(prefix):]: env["value"] for k, env in _build(bundle)["sections"]["structure"].items()
            if k.startswith(prefix)}


@pytest.mark.parametrize("spot,side,relative,closed,direction", [
    (49092.60, "high", "above", "below", "above"),
    (47000, "low", "below", "above", "below"),
    (48253.04, "high", "at", "below", "above"),
    (47700, "low", "at", "above", "below"),
])
def test_extreme(primary_bundle, spot, side, relative, closed, direction):
    sample(primary_bundle, spot)
    data = read(primary_bundle)
    assert data["result"] == "complete"
    assert data["window_" + side] == (48253.04 if side == "high" else 47700)
    assert data["spot_vs_" + side] == relative
    assert data["close_vs_prior_" + side] == closed
    assert data["nearest_" + direction] == []
    assert data[("at_" if relative == "at" else "crossed_") + side]
    packet = _build(primary_bundle)
    assert not any("fractal" in gap or ".sr.h1." in gap or ".sr.d1." in gap or "_72b" in gap for gap in packet["gaps"])


def test_daily_and_hourly_price_order(primary_bundle):
    bars = sample(primary_bundle, 48150)
    raw = primary_bundle["binance_spot"]
    for row, source in zip(raw["k1d"][-73:], bars):
        row[1:5] = source[1:5]
    for frame in ("h1", "d1"):
        data = read(primary_bundle, frame)
        assert data["nearest_above"][0][0] == 48200
        assert data["recent_above"][0][0] == 48253.04
    raw["ticker"]["price"] = 49092.60
    assert read(primary_bundle, "d1")["nearest_above"] == []
    legacy = _build(primary_bundle)["sections"]["structure"]["structure.binance.d1_fractal_upper_usd"]
    assert "spot above" in legacy["notes"][1]
    raw["ticker"]["price"] = 47850
    assert read(primary_bundle)["nearest_below"][0][0] == 47800


@pytest.mark.parametrize("close,side,relative", [(49000, "high", "above"), (47000, "low", "below"),
                                                  (48253.04, "high", "at"), (47700, "low", "at")])
def test_excludes_test_bar(primary_bundle, close, side, relative):
    bars = sample(primary_bundle)
    bars[-1][2:5] = [50000, 46000, close]
    assert read(primary_bundle)["close_vs_prior_" + side] == relative


@pytest.mark.parametrize("issue", ["short", "duplicate", "gap", "missing_feed", "invalid_bar", "nan"])
def test_unusable(primary_bundle, issue):
    bars = sample(primary_bundle)
    if issue == "short":
        del bars[:2]
    elif issue == "duplicate":
        bars[-6] = bars[-5]
    elif issue == "gap":
        del bars[-6]
    elif issue == "missing_feed":
        bars.clear()
    else:
        bars[-3][2] = 1 if issue == "invalid_bar" else "nan"
    data = read(primary_bundle)
    assert data["coverage"] == ("invalid_bar" if issue == "nan" else "gap" if issue == "duplicate" else issue)
    assert data["nearest_above"] is None
    assert any(".sr.h1." in g for g in _build(primary_bundle)["gaps"])


def test_closed_only(primary_bundle):
    bars = sample(primary_bundle, None)
    bars[-3][2] = 52000
    data = read(primary_bundle)
    assert data["nearest_above"] is None and data["result"] == "missing_spot"
    assert max(r[0] for r in data["pivot_high"]) == 48253.04
    primary_bundle["binance_spot"]["ticker"]["price"] = 51000
    assert read(primary_bundle)["pivot_high"] == data["pivot_high"]
    bars[-4][2] = 53000
    assert read(primary_bundle)["pivot_high"][-1][0] == 53000
    del bars[-6:]
    assert _build(primary_bundle)["sections"]["structure"][SR + "h1.coverage"]["status"] == "STALE"


def test_service(primary_bundle, tmp_path):
    sample(primary_bundle)
    packet = _build(primary_bundle)
    assert packet["content_hash"] == _build(primary_bundle)["content_hash"]
    path = tmp_path / "packet.json"
    path.write_text(json.dumps(packet, allow_nan=False))
    svc = PacketService(path, allow_dir=tmp_path)
    key = SR + "h1.nearest_above"
    assert svc.list_metrics(prefix=SR)["count"] > 0
    assert svc.get_metric(key)["key"] == key
    assert svc.get_snapshot("structure")["data"][key]["value"] == []
    assert svc.get_health()["hub_status"] == packet["hub_status"]


def test_exact_window_and_longer_reference(primary_bundle):
    bars = sample(primary_bundle)
    bars[0][2] = 53000
    data = read(primary_bundle)
    assert data["prior_high"] == 53000 and data["window_high"] == 48253.04
    del bars[0]
    data = read(primary_bundle)
    assert data["prior_high"] is None and data["nearest_above"] == []
    assert data["result"] == "complete"


@pytest.mark.parametrize("tick", ["inf", "nan", 0, -10, 1e10])
def test_bad_spot(primary_bundle, tick):
    sample(primary_bundle, tick)
    metrics = _build(primary_bundle)["sections"]["structure"]
    assert metrics[SR + "h1.nearest_above"]["status"] == "CONFLICT"
    assert metrics[SR + "h1.window_high"]["status"] == "OK"


def test_forming_and_ties(primary_bundle):
    bars = sample(primary_bundle, 48150)
    bars[-10][2] = 48200
    data = read(primary_bundle)
    assert data["nearest_above"] == data["recent_above"]
    forming = bars[-1].copy()
    forming[0] += 3600000
    forming[6] += 3600000
    forming[2] = 55000
    bars.append(forming)
    assert data == read(primary_bundle)


def test_daily_missing_history(primary_bundle):
    sample(primary_bundle)
    del primary_bundle["binance_spot"]["k1d"][-10]
    data = read(primary_bundle, "d1")
    assert data["coverage"] == "gap" and data["nearest_below"] is None
    assert read(primary_bundle)["result"] == "complete"
