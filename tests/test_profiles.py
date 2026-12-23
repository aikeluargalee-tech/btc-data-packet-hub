"""Exact closed Binance 1h profile coverage through the production builder."""
import json

import pytest
from conftest import NOW_TS
from test_collectors import _build
from test_zones import candles, make_raw

from btc_packet_hub.cli import validate_packet
from btc_packet_hub.mcp_server import PacketService
from btc_packet_hub.profiles import WINDOWS
from btc_packet_hub.timefmt import to_iso_utc

END = int(NOW_TS)
BASE = "structure.binance."


def build(bundle, rows):
    raw = bundle["binance_spot"] = make_raw()
    raw["k1h"] = rows
    return _build(bundle)


def levels(packet, tag):
    m = packet["sections"]["structure"]
    return [m[BASE+tag+"_"+k+"_usd"] for k in ("poc", "vah", "val")]


def coverage(packet, tag):
    return packet["sections"]["structure"][BASE+tag+"_coverage"]


@pytest.mark.parametrize("n", [23, 24, 167, 168, 719, 720])
def test_thresholds_and_forming(primary_bundle, n):
    rows = candles(END,n)
    forming = candles(END+3600,1)[0]
    forming[2] = 99999
    p = build(primary_bundle,[forming]+rows[::-1])
    for count,tag in WINDOWS:
        c = coverage(p,tag)
        assert c["value"][:6] == [count,min(n,count),END-min(n,count)*3600,END,END,3600]
        for e,expected in zip(levels(p,tag),[950,1100,900]):
            assert e["value"] == (expected if n>=count else None)
            assert e["status"] == ("OK" if n>=count else "MISSING")
            assert e["reason"] == (None if n>=count else "short_history")


@pytest.mark.parametrize("defect", ["gap","conflict","identical","invalid"])
def test_slot_isolation(primary_bundle, defect):
    rows = candles(END,730)
    if defect=="gap":
        rows[-200] = rows[-201].copy()
    elif defect=="invalid":
        rows[-200][5] = -1
    else:
        rows.append(rows[-200].copy())
        if defect=="conflict":
            rows[-1][5] = 10
    p = build(primary_bundle,rows)
    for tag in ("vp24h","vp7d"):
        assert all(e["status"]=="OK" for e in levels(p,tag))
    e = levels(p,"vp30d")[0]
    assert e["reason"] == dict(gap="hourly_gap", conflict="contradictory_hour",
                               identical=None, invalid="invalid_hour")[defect]
    assert e["status"] == dict(gap="MISSING", conflict="CONFLICT",
                               identical="OK", invalid="CONFLICT")[defect]
    c = coverage(p,"vp30d")["value"]
    assert c[1] == (720 if defect=="identical" else 719)
    if defect in ("identical","gap"):
        assert c[6] == 1


def test_stale_endpoint_does_not_shift_window(primary_bundle):
    old = END-6*3600
    p = build(primary_bundle,candles(old,730))
    for n,tag in WINDOWS:
        c = coverage(p,tag)
        assert c["status"]=="STALE" and c["as_of_utc"]==to_iso_utc(old)
        assert c["value"][1:5]==[n-6,END-n*3600,old,END]
        assert all(e["value"] is None and e["status"]=="MISSING"
                   and e["reason"]=="missing_latest_hour" for e in levels(p,tag))


def test_zero_and_missing(primary_bundle):
    rows = candles(END,720)
    for row in rows[-24:]:
        row[5]=row[9]=0
    p = build(primary_bundle,rows)
    assert coverage(p,"vp24h")["value"][7:]==[24,"zero_total_volume"]
    assert all(e["reason"]=="zero_total_volume" and e["value"] is None for e in levels(p,"vp24h"))
    assert levels(p,"vp7d")[0]["value"]==950
    p = build(primary_bundle,[])
    assert all(e["status"]=="MISSING" and e["as_of_utc"] is None for e in levels(p,"vp24h"))


def test_profile_packet_and_service(primary_bundle,tmp_path):
    p=build(primary_bundle,candles(END,168))
    path=tmp_path/"vp.json"
    path.write_text(json.dumps(p,allow_nan=False))
    assert not validate_packet(json.loads(path.read_text()))
    svc=PacketService(path,allow_dir=tmp_path)
    assert svc.list_metrics(prefix=BASE+"vp")["count"]==12
    assert svc.get_health()["hub_status"]==p["hub_status"]
    for _,tag in WINDOWS:
        for field in ("poc","vah","val"):
            key=BASE+tag+"_"+field+"_usd"
            assert svc.get_metric(key)["key"]==key
            assert svc.get_snapshot("structure")["data"][key]==p["sections"]["structure"][key]
