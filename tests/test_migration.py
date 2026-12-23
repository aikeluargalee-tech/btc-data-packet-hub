"""Replay gates and signed migration checks using explicitly sliced observations."""
import json
from collections import Counter

import pytest

from btc_packet_hub.collectors.spot import collect_binance_spot
from btc_packet_hub.normalize import load_contract
from btc_packet_hub.profiles import DETAIL, HOUR
from btc_packet_hub.zones import STEP, boundary
from test_profiles import END, candles
from test_zones import make_raw


def read(raw, now=END):
    return collect_binance_spot(now, load_contract(), raw_override=raw)[1]["structure"]


def price_rows(prices):
    rows = candles(END, len(prices))
    for row, px in zip(rows, prices):
        row[1:6] = [px,px,px,px,1]
        row[9] = 0
    return rows


def hand_poc(rows):
    # Independent for the one-price, one-BTC candles in this test.
    counts = Counter(r[1]//100 for r in rows)
    return min(k for k in counts if counts[k] == max(counts.values()))*100+50


@pytest.mark.parametrize("old,new", [(45101,45401),(45701,45101),(45101,45101)])
def test_signed_moves(old,new):
    raw = make_raw()
    rows = raw["k1h"] = price_rows([old]*24+[new]*24)
    m = read(raw)
    series = m[DETAIL+"vp24h.history"]["value"]
    assert len(series)==25
    assert [r[0] for r in series]==list(range(END-24*HOUR,END+1,HOUR))
    for i, row in enumerate(series):
        assert row[1] == hand_poc(rows[i:i+24])
    for lag in (1,24):
        prev, current = hand_poc(rows[-24-lag:-lag]),hand_poc(rows[-24:])
        assert m[DETAIL+f"vp24h.move_{lag}h"]["value"] == [
            END-lag*HOUR,END,prev,current,current-prev,100*(current-prev)/prev,(current-prev)//100]
    assert read(raw)[DETAIL+"vp24h.history"] == m[DETAIL+"vp24h.history"]


def test_744th_hour_isolated():
    raw = make_raw()
    raw["k1h"] = candles(END,744)
    before = read(raw)
    del raw["k1h"][0]
    after = read(raw)
    for key in ("vp30d.move_1h","vp7d.move_24h","vp30d.bins"):
        assert after[DETAIL+key]==before[DETAIL+key]
    assert before[DETAIL+"vp30d.move_24h"]["value"][4]==0
    missing = after[DETAIL+"vp30d.move_24h"]
    assert missing["status"]=="MISSING" and missing["reason"]=="short_history"
    assert after["structure.binance.vp30d_poc_usd"]["value"]==950


@pytest.mark.parametrize("frame",["4h","1d"])
@pytest.mark.parametrize("side,column,price",[("high",2,1100),("low",3,900)])
def test_confirmation_and_moving_anchor(frame,side,column,price):
    raw = make_raw()
    end = boundary(END,frame)
    step = STEP[frame]
    rows = raw["k"+frame]
    rows[-4][column] = price
    key = DETAIL+f"anchor_{frame}_{side}."
    expected = f"{frame}/pivot_{side}/{end-4*step}"
    assert read(raw,end-.001)[key+"anchor"]["value"][2] != expected
    current = read(raw,end)
    a = current[key+"anchor"]["value"]
    assert a[2:8]==[expected,price,end-4*step,end,end,HOUR]
    assert a[8][0:2]==[4*step//HOUR]*2
    assert current[key+"stats"]["value"][6]==5*4*step//HOUR
    assert current[key+"levels"]["value"]==[950,1100,900]
    assert current[key+"nodes"]["value"]==[]
    # A new, higher or lower pivot confirms four native bars later.
    future = end+4*step
    rows.extend(candles(future,4,step))
    rows[-4][column] = price+(100 if side=="high" else -100)
    raw["k1h"] = candles(future, (future-END)//HOUR+730)
    assert read(raw,end)[key+"anchor"] == current[key+"anchor"]
    assert read(raw,end)[key+"bins"] == current[key+"bins"]
    assert read(raw,future)[key+"anchor"]["value"][2]==f"{frame}/pivot_{side}/{end}"


def test_missing_anchor_input_and_no_fallback():
    raw = make_raw()
    for i,row in enumerate(raw["k1d"]):
        row[2]=1020+i
    raw["k1d"][-45][2]=2000
    key = DETAIL+"anchor_1d_high."
    old = read(raw)
    meta = old[key+"anchor"]["value"]
    assert meta[3]==2000 and meta[8][0]>730
    assert old[key+"levels"]["reason"]=="short_history"
    assert old[key+"bins"]["value"] is None
    raw["k1d"][-6][2]=1900
    del raw["k1h"][-20]
    newer = read(raw)
    assert newer[key+"anchor"]["value"][3]==1900
    assert newer[key+"levels"]["reason"]=="hourly_gap"
    assert newer[key+"nodes"]["value"] is None


def test_history_prefix_survives_future_append():
    raw=make_raw()
    end=END-HOUR
    earlier=read(raw,end)
    raw["k1h"][-1][5]=5000
    raw["k1h"][-1][2]=1300
    later=read(raw,END)
    for tag in ("vp24h","vp7d","vp30d"):
        key=DETAIL+tag+".history"
        assert earlier[key]["value"][1:]==later[key]["value"][:-1]
        assert read(raw,end)[key]==earlier[key]
        assert json.loads(json.dumps(later[key],allow_nan=False))==later[key]
