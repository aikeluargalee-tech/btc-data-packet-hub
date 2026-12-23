"""Confluence grouping and end-to-end provenance checks."""
import json

from conftest import NOW_TS
from test_collectors import _build
from test_zones import make_raw
from btc_packet_hub.confluence import PREFIX, sources
from btc_packet_hub.zones import DAY, STEP, Point, boundary, history
from btc_packet_hub.mcp_server import PacketService


def test_shared_extreme_and_uncertainty():
    raw = make_raw()
    t = boundary(int(NOW_TS), "1d") - 3600
    points = []
    for frame in ("1h", "4h", "1d"):
        start = boundary(t, frame)
        next(r for r in raw["k"+frame] if r[0] == start*1000)[2] = 1100
        points.append(Point(frame, "pivot_high", 1100, start, start, start+STEP[frame], start+STEP[frame]))
    next(r for r in raw["k15m"] if r[0] == t*1000)[2] = 1100
    tables,_ = history(raw,int(NOW_TS))
    shared = sources(points,tables)
    assert len(shared)==1 and len(shared[0][-1])==3 and shared[0][0]=="resolved_slot"
    assert shared[0][1:3]==[t,t+900]
    del tables["15m"][t]
    assert sources(points,tables)[0][0]=="uncertain_coverage"
    points.append(Point("1h","vwap168",1100,t,t,t+3600,t+3600))
    groups = sources(points,tables)
    assert len(groups)==2 and any(g[0]=="related" for g in groups)


def test_weekly_tie_and_disjoint():
    raw=make_raw()
    t=boundary(int(NOW_TS),"1w")-STEP["1w"]
    tables,_=history(raw,int(NOW_TS))
    points=[Point(f,"previous_high",1020,a,a,a+STEP[f],a+STEP[f])
            for f,a in [("1w",t),("1d",t),("1d",t+DAY)]]
    assert len(sources(points,tables))==3
    assert sources(points[:1],tables)[0][0]=="uncertain_tie"


def test_real_entry_and_missing_recent(primary_bundle,tmp_path):
    raw=primary_bundle["binance_spot"]=make_raw()
    pkt=_build(primary_bundle)
    m=pkt["sections"]["structure"]
    path=tmp_path/"hub.json"
    path.write_text(json.dumps(pkt,allow_nan=False))
    svc=PacketService(path,allow_dir=tmp_path)
    assert svc.list_metrics(prefix=PREFIX)["count"]==11
    assert svc.get_metric(PREFIX+"sources")["key"]==PREFIX+"sources"
    assert svc.get_snapshot("structure")["data"]==m
    assert svc.get_health()["hub_status"]==pkt["hub_status"]
    assert m[PREFIX+"close_1h"]["value"]==1000
    assert any(p[2]=="month_high" for p in m["structure.binance.sr.zones.points"]["value"])
    assert m[PREFIX+"sources"]["status"]=="OK"
    del raw["k1h"][-1]
    stale=_build(primary_bundle)
    assert stale["sections"]["spot_flow"]["spot_flow.binance.spot_usd"]["status"]=="OK"
    assert stale["sections"]["structure"][PREFIX+"close_1h"]["status"]=="MISSING"
    assert PREFIX+"close_1h:MISSING" in stale["gaps"]


def test_trace_as_of(primary_bundle):
    primary_bundle["binance_spot"]=make_raw()
    m=_build(primary_bundle)["sections"]["structure"]
    e,z,points,groups,summary,missing=m[PREFIX+"trace_15m"]["value"]
    assert e[0]==z[5] and e[2]==z[1] and e[3:5]==z[2:4]
    assert set(z[6])=={p[0] for p in points}=={k for g in groups for k in g[-1]}
    assert all(p[8]<=e[0] for p in points)
    assert summary[17]==e[0] and summary[8]>=1


def test_inconsistent_intervals_remain_visible(primary_bundle):
    packet = _build(primary_bundle)
    links = packet["sections"]["structure"][PREFIX+"sources"]
    assert links["status"] == "CONFLICT"
    assert links["reason"] == "inconsistent_extreme"
    assert PREFIX+"sources:CONFLICT" in packet["gaps"]


def test_previous_metadata_and_change(primary_bundle, tmp_path):
    from btc_packet_hub.normalize import fetch_and_build
    import pathlib
    fixture = pathlib.Path(__file__).parent / "fixtures"
    path = tmp_path / "packet.json"
    def build():
        return fetch_and_build(offline_dir=fixture, now_ts=NOW_TS, existing_out_path=path)
    packet = build()
    path.write_text(json.dumps(packet))
    same = build()
    assert same["pack_no"] == packet["pack_no"] and same["upstream_unchanged"]
    packet["content_hash"] = "sha256:"+"0"*64
    path.write_text(json.dumps(packet))
    changed = build()
    assert changed["pack_no"] == packet["pack_no"]+1 and not changed["upstream_unchanged"]
