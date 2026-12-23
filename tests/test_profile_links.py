"""Matched-clock, independent membership and off-schedule comparison checks."""
import json
import pytest

from btc_packet_hub.collectors.spot import collect_binance_spot
from btc_packet_hub.normalize import load_contract
from btc_packet_hub.profile_links import LINKS, join_bands
from btc_packet_hub.profiles import DETAIL
from btc_packet_hub.zones import DAY
from test_profiles import END, candles
from test_zones import make_raw
from tools.profile_study import capture, study


def zone(lo,hi,clock=END):
    return ["line","known-version",lo,hi,clock-3600,clock,["1h/pivot_high/1"]]


def test_bands_overlap_near_excluded_and_shared():
    z=zone(45100,45180)
    rows=join_bands("vp7d",None,END-7*DAY,END,[45150,45300,45000],
                    [["HVN",45000,45100],["LVN",45200,45300]],[z],END)
    assert [(r[2],r[-2:]) for r in rows]==[
        ("POC",[0,"overlap"]),("VAL",[100,"near"]),("HVN",[0,"overlap"]),("LVN",[20,"near"])]
    other=join_bands("vp30d",None,END-30*DAY,END,[45150,45300,45000],[],[z],END)
    assert rows[0][3]==other[0][3]==45150 and rows[0][0]!=other[0][0]
    assert min(rows[0][6],other[0][6])-max(rows[0][5],other[0][5])==7*DAY
    assert rows[0][7:11]==["known-version",45100,45180,END]


@pytest.mark.parametrize("lag,offset",[(3600,0),(0,900),(0,-900)])
def test_mismatched_cutoffs(lag,offset):
    with pytest.raises(ValueError):
        join_bands("vp24h",None,END-DAY,END-lag,[100,200,50],[],[zone(50,200,END+offset)],END)


def test_production_replay_before_test_candle():
    raw=make_raw()
    def read():
        return collect_binance_spot(END-900,load_contract(),raw_override=raw)[1]["structure"]
    before=read()
    keys=[k for k in before if k.startswith(LINKS)]
    assert len(keys)==7
    for k in keys:
        assert before[k]["value"]
        for row in before[k]["value"]:
            assert row[6]==END-3600 and row[10]==END-900
            assert row[7] in {z[1] for z in before["structure.binance.sr.zones.bounds"]["value"]}
            if "anchor" in k:
                assert row[1]==before[DETAIL+row[0]+".anchor"]["value"][2]
    raw["k15m"][-1][2]=2000
    raw["k1h"][-1][5]=123456
    after=read()
    assert all(after[k]==before[k] for k in keys)
    del raw["k1h"][-250]
    missing=read()
    assert missing[LINKS+"vp30d"]["status"]=="MISSING"
    assert missing[DETAIL+"vp24h.stats"]["status"]=="OK"
    assert missing[LINKS+"vp24h"]["status"]=="MISSING"
    assert "partial_zone_catalogue" in missing[LINKS+"vp24h"]["reason"]


def test_pages_boundaries_and_failure_isolation():
    calls=[]
    def fetch(url,**kwargs):
        calls.append(url)
        step=3600 if "interval=1h" in url else 900
        end=(int(url.split("endTime=")[1].split("&")[0])+1)//1000
        rows=candles(end,960,step)
        for row in rows:
            row[5]=step/900
        if len(calls)==2:
            rows[0]=rows[-1]
        return rows,None,"test"
    data=capture(END,fetch)
    data["capture_seconds"]=0
    assert len(calls)==6 and calls[1]==calls[2]
    assert len(data["k15m"])==3840 and len(data["k1h"])==960
    result=study(data)
    assert result["missing_fraction"]==0
    for row in result["cases"]:
        assert row["delta_btc"]==0
        assert row["15m"]["count"]==4*row["1h"]["count"]
        assert row["start"]+row["days"]*DAY==row["end"]
    del data["k15m"][0]
    result=study(data)
    assert result["missing_fraction"]==1/9
    assert result["missing_by_frame"]["1h"]==0
    json.dumps(result,allow_nan=False)


def test_failed_optional_source():
    data=capture(END,lambda *a,**kw:(None,"offline",None))
    data["capture_seconds"]=0
    assert len(data["requests"])==10
    assert study(data)["missing_fraction"]==1


def test_link_status_and_input_time_precedence():
    from btc_packet_hub.profile_links import publish_links
    from btc_packet_hub.timefmt import to_iso_utc

    metrics = collect_binance_spot(END, load_contract(), raw_override=make_raw())[1]["structure"]
    stats = metrics[DETAIL+"vp24h.stats"]
    stats.update(status="STALE", reason="old_input", as_of_utc=to_iso_utc(END-7200))
    captured = {}

    def put(section, key, value, unit, source, epi, timestamp, cadence, **kwargs):
        captured[key] = (value, timestamp, kwargs["missing_reason"], kwargs["conflict_reason"])

    publish_links(put, metrics, END)
    assert captured[LINKS+"vp24h"] == (None, END-7200, "STALE:old_input", None)
    assert captured[LINKS+"vp7d"][0]
    metrics[DETAIL+"vp24h.nodes"].update(status="MISSING", reason="missing_nodes")
    publish_links(put, metrics, END)
    assert captured[LINKS+"vp24h"][2] == "MISSING:missing_nodes"
    metrics["structure.binance.sr.zones.bounds"].update(status="CONFLICT", reason="bad_bounds")
    publish_links(put, metrics, END)
    assert captured[LINKS+"vp24h"][3] == "bad_bounds"
