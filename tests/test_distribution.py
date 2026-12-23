"""Controlled candle allocations, independent expectations and serialized evidence."""
import json
import math
from pathlib import Path

import jsonschema
import pytest

from btc_packet_hub.cli import validate_packet
from btc_packet_hub.indicators import KlineBar, distribution, volume_profile
from btc_packet_hub.mcp_server import PacketService
from btc_packet_hub.profiles import DETAIL, nodes
from test_profiles import build, candles, END, levels


def bar(low, high, volume):
    return KlineBar(0,3599,low,high,low,high,volume,0)


def grid(volumes):
    return distribution([bar(45001+i*100,45001+i*100,v)
                         for i,v in enumerate(volumes) if v is not None])


def test_twenty_btc():
    g = grid([1,4,8,5,2])
    assert g.input_btc == g.allocated_btc == 20
    assert g.levels == {"poc":45250,"val":45100,"vah":45400}
    assert g.area_btc == 17
    assert g.area_btc/g.allocated_btc == .85
    assert nodes(g) == [["HVN",45200,45300,45250,8,.4,True]]


def test_ties_and_edges():
    assert grid([4,4,1]).levels["poc"] == 45050
    assert grid([3,5,3]).levels == {"poc":45150,"val":45100,"vah":45300}
    assert [r[2] for r in distribution([bar(45099,45300,8)]).rows()] == [2]*4
    assert distribution([bar(45100,45100,3)]).levels["poc"] == 45150
    assert grid([1,2,3]).levels == {"poc":45250,"val":45100,"vah":45300}


def test_peaks_trough_plateau_and_no_invented_nodes():
    assert nodes(grid([1,5,5,1,4,1])) == [
        ["HVN",45100,45300,45200,10,10/17,True],
        ["LVN",45300,45400,45350,1,1/17,False],
        ["HVN",45400,45500,45450,4,4/17,False]]
    for v in ([2,2,2], [1,2], [9,10,9], [1,2,None,3,1], [1,2,0,3,1]):
        assert nodes(grid(v)) == []
    assert len(nodes(grid([4,5,4]))) == 1


def test_gaps_and_zeros():
    g = grid([3,None,0,4])
    assert g.rows()[1][-1]=="gap" and g.rows()[2][-1]=="zero"
    assert g.levels == {"poc":45350,"val":45000,"vah":45400}
    assert g.area_btc == 7
    assert grid([0,0]).levels is None
    assert grid([0,0]).rows()[0][3] is None


@pytest.mark.parametrize("width", [0,-1,math.nan,math.inf,1e-320])
def test_width(width):
    assert volume_profile([bar(45000,45010,1)],width) is None


@pytest.mark.parametrize("bad", [bar(50,49,1),bar(0,100,1),bar(50,math.inf,1),
                                  bar(100,100,-1),bar(100,100,math.nan),bar(100,100,math.inf)])
def test_bad_bar(bad):
    assert volume_profile([bad]) is None


def test_grid_bounds():
    for rows in ([bar(100,1e8,1)], [bar(100,100,1),bar(1e8,1e8,2)],
                 [bar(100,200000,1)]*126):
        with pytest.raises(ValueError,match="profile_grid_limit"):
            distribution(rows)
        assert volume_profile(rows) is None
    assert math.isclose(sum(r[2] for r in distribution([bar(100,204800,1)]).rows()),1)


def test_serialized_distribution(primary_bundle,tmp_path):
    rows = candles(END,24)
    for i,row in enumerate(rows):
        price = 45001+100*(i%5)
        row[1:6] = [price]*4 + [[1,4,8,5,2][i] if i<5 else 0]
        row[9]=0
    p=build(primary_bundle,rows)
    path=tmp_path/"profile.json"
    path.write_text(json.dumps(p,allow_nan=False))
    saved=json.loads(path.read_text())
    jsonschema.validate(saved,json.loads(Path("schema/master_packet_v1.schema.json").read_text()))
    assert not validate_packet(saved)
    svc=PacketService(path,allow_dir=tmp_path)
    m=svc.get_snapshot("structure")["data"]
    assert svc.list_metrics(prefix=DETAIL)["count"] == 38
    prefix=DETAIL+"vp24h."
    assert svc.get_metric(prefix+"nodes")["key"]==prefix+"nodes"
    assert m[prefix+"stats"]["value"][6:] == [20,20,0,17,.85]
    assert [b[2] for b in m[prefix+"bins"]["value"]] == [1,4,8,5,2]
    assert m[prefix+"nodes"]["value"] == [["HVN",45200,45300,45250,8,.4,True]]
    assert m[DETAIL+"vp7d.nodes"]["value"] is None
    assert [e["value"] for e in levels(saved,"vp24h")] == [45250,45400,45100]


def test_window_limit_and_zero_total(primary_bundle):
    rows=candles(END,720)
    rows[10][2]=1e8
    for row in rows[-24:]:
        row[5]=row[9]=0
    p=build(primary_bundle,rows)
    m=p["sections"]["structure"]
    assert m[DETAIL+"vp30d.bins"]["reason"]=="profile_grid_limit"
    assert m[DETAIL+"vp7d.bins"]["status"]=="OK"
    assert m[DETAIL+"vp24h.stats"]["value"][6:]==[0,0,0,0,None]
    assert m[DETAIL+"vp24h.nodes"]["reason"]=="zero_total_volume"
