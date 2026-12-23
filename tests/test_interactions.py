"""Independent expected OHLC sequences through the production replay engine."""
import json
from types import SimpleNamespace

import pytest

from conftest import NOW_TS
from test_collectors import _build
from test_zones import make_raw
from btc_packet_hub.indicators import KlineBar
from btc_packet_hub.interactions import PREFIX, align, replay
from btc_packet_hub.zones import history, snapshot

T = int(NOW_TS)
S = 900
OUT = (95, 98, 94, 95)
TOUCH = (96, 104, 95, 98)
INSIDE = (98, 108, 97, 105)
BREAK = (105, 115, 103, 113)
CLEAR = (113, 118, 112, 114)
HOLD = (114, 116, 106, 112)
BACK = (112, 113, 104, 105)
FAIL = (105, 106, 95, 97)
WICK = (95, 115, 92, 96)
PATH = [INSIDE, BREAK, CLEAR, HOLD, BACK, FAIL]


def zone(t, lo=100, hi=110, keys=None):
    return ["line", str(t), lo, hi, T-3600, t, keys or ["1h/pivot_low/1"]]


def run(path, mirror=False, previous=True):
    table = {}
    for i, row in enumerate([OUT]*15 + path, -15):
        if row is None or (not previous and i == -1):
            continue
        t = T+i*S
        o,h,low,c = row
        if mirror:
            o,h,low,c = 210-o,210-low,210-h,210-c
        table[t] = KlineBar(t,t+S-1,o,h,low,c,2,1)

    def frozen(t):
        return SimpleNamespace(zones=[zone(t)], volatility=[4], missing=[])

    return replay({"15m": table}, "15m", T+len(path)*S, frozen, start=T)


@pytest.mark.parametrize("mirror", [False, True])
def test_breach_hold_failure_and_restart(mirror):
    prev = []
    for n in range(1, len(PATH)+1):
        coverage, rows, _, events = run(PATH[:n], mirror)
        assert events[:len(prev)] == prev
        prev = events
        assert coverage[3] == n
        if n == 2:
            assert rows[0][10:13] == [1, 0, 0]
            assert rows[0][29] is False
        if n == 4:
            assert rows[0][29] is True
            assert "role_reversal" in events[-1][5]
            assert events[-1][13:15] == [2, 1800]
    assert rows[0][8:13] == [2, 1, 1, 1, 1]
    assert rows[0][13:16] == ([3, 2, 1] if mirror else [1, 2, 3])
    assert "failed_break" in events[-1][5] and events[-1][13:15] == [4,3600]
    assert rows[0][29] is False
    assert run(PATH,mirror)[3] == events


def test_ten_overlaps_exit_reentry_and_reaction():
    _,rows,_,events = run([TOUCH]*10+[OUT,TOUCH])
    row = rows[0]
    assert row[8:10] == [2,2] and row[18:20] == [True,True]
    assert row[21:25] == [22,1,0,1]
    assert sum("visit" in e[5] for e in events) == 2
    assert run([TOUCH])[1][0][22:25] == [0,None,1]
    assert run([TOUCH,OUT,OUT,OUT])[1][0][23] == 0.75


@pytest.mark.parametrize("mirror", [False, True])
def test_wick_gap_and_span(mirror):
    _,rows,_,events = run([WICK],mirror)
    assert rows[0][20] == 5
    assert {"wick_return","span_unresolved"} <= set(events[0][5])
    for path in ([CLEAR,HOLD], [(95,117,94,115),CLEAR,HOLD]):
        _,rows,_,events = run(path,mirror)
        assert rows[0][10:13] == [0,0,0]
        assert any(x.endswith("unresolved") for x in events[0][5])
    assert not run([INSIDE,BREAK,HOLD],mirror)[1][0][11]


def test_unknown_gaps_and_unfinished():
    _,rows,_,events = run([TOUCH],previous=False)
    assert "unknown_side" in events[0][5] and rows[0][22:24] == [0,None]
    coverage,rows,ended,_ = run([INSIDE,BREAK,None,HOLD])
    assert coverage[4] == [[T+2*S,"bar"]]
    assert rows[0][11] == 0 and ended[0][6] == "interrupted"
    assert ended[0][24] == 1
    assert run([INSIDE,BREAK]+[CLEAR]*8+[BACK,FAIL])[1][0][12] == 0


def test_geometry_and_membership():
    active,_ = align([], [zone(T,keys=["p","rolling1"])], T)
    continued,ended = align(active,[zone(T+S,keys=["p","rolling2"])],T+S)
    assert not ended and continued[0][1] is active[0][1]
    for changed in ([zone(T+S,hi=111,keys=["p"])], [zone(T+S,keys=["p","q","r"])],
                    [zone(T+S,keys=["p"]),zone(T+S,keys=["rolling1"])]):
        new,ended = align(active,changed,T+S)
        assert len(ended) == 1 and new[0][1].prior == [str(T)]
        assert new[0][1] is not active[0][1]


def test_full_constructor_no_future_leak():
    raw = make_raw()
    def at_clock(clock, end):
        tables,_ = history(raw,clock)
        return replay(tables,"15m",end,lambda t:snapshot(tables,t),start=T-8*S)
    old = at_clock(T-4*S,T-4*S)
    raw["k15m"][-1][2] = 2000
    assert at_clock(T,T-4*S) == old
    assert at_clock(T,T)[3][:len(old[3])] == old[3]


def test_packet_live_independence_conflict_and_missing(primary_bundle):
    raw = primary_bundle["binance_spot"] = make_raw()
    def fields():
        return {k[len(PREFIX):]:v for k,v in _build(primary_bundle)["sections"]["structure"].items()
                if k.startswith(PREFIX)}
    a = fields()
    assert len(a) == 20 and a["15m.coverage"]["value"][2:4] == [32,32]
    assert a == json.loads(json.dumps(fields(),allow_nan=False))
    raw["ticker"]["price"] = 5000
    assert a == fields()
    raw["k15m"].append(raw["k15m"][-1].copy())
    assert fields() == a
    raw["k15m"][-1][5] = 123456
    assert fields()["15m.log"]["status"] == "CONFLICT"
    raw["k15m"] = []
    assert fields()["15m.log"]["status"] == "MISSING"
