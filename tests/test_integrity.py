"""Clock, exact-slot, identity, and partial-input checks through production paths."""
import copy
import json
from pathlib import Path
from datetime import datetime

from conftest import make_primary_bundle, NOW_TS
from test_collectors import _build
from btc_packet_hub.cli import validate_packet
from btc_packet_hub.collectors.spot import collect_binance_spot
from btc_packet_hub.collectors.derivs import collect_okx_market
from btc_packet_hub.indicators import book_bands, realized_vol_30d
from btc_packet_hub.crosscheck import build_cross_checks
from btc_packet_hub.freshness import current
from btc_packet_hub.normalize import load_contract, HEATMAP_KEY
from btc_packet_hub.mcp_server import PacketService


def test_live_clock_without_mutation(monkeypatch, tmp_path):
    packet = json.loads(Path("data/master_packet_v1.json").read_text())
    t = datetime.fromisoformat(packet["generated_at_utc"]).timestamp()
    key = "spot_flow.binance.spot_usd"
    path = tmp_path / "clock.json"
    original = json.dumps(packet)
    path.write_text(original)
    monkeypatch.setattr("btc_packet_hub.freshness.time.time", lambda: t+14400)
    service = PacketService(path)
    item = service.get_metric(key)
    assert item["current"]["status"] == "STALE"
    assert item["current"]["age_h"] == 4
    assert item["metric"]["status"] == packet["sections"]["spot_flow"][key]["status"]
    assert service.list_metrics(prefix=key,status="OK")["count"] == 0
    listed = service.list_metrics(prefix=key,status="STALE")
    assert listed["count"] == 1
    match = listed["metrics"][0]
    assert match["build_status"] == "OK" and match["status"] == match["current"]["status"] == "STALE"
    assert item["cross_checks_basis"] == "at_build_only"
    health = service.get_health()["current"]
    assert health["cross_checks_basis"] == "at_build_only"
    assert not health["complete"] and key in health["required_issues"]
    assert HEATMAP_KEY not in health["required_issues"]
    assert current(packet,t+7200)["metrics"][key]["status"] == "OK"
    assert path.read_text() == original


def test_0716_replay():
    hour = int(datetime.fromisoformat("2026-12-22T07:00:00+00:00").timestamp())
    now = hour+960
    raw = make_primary_bundle(hour)["binance_spot"]
    bars = raw["k15m"]
    bars[-1] = copy.copy(bars[-2])
    bars[-1][0],bars[-1][6],bars[-1][9] = hour*1000,(hour+900)*1000-1,"90"
    raw["k1h"][-1][9] = "290"
    for row in bars[:-1]:
        row[6] += 999
    cfg = load_contract()

    def read(t=now):
        sections = collect_binance_spot(t,cfg,raw_override=raw)[1]
        check = build_cross_checks(sections,cfg)[-1]
        sf = sections["spot_flow"]
        return (sf["spot_flow.binance.spot_cvd_1h_btc"]["value"],
                sf["spot_flow.binance.spot_cvd_1h_aligned_btc"],check)

    base = read()
    assert base[0] == 140 and base[1]["value"] == 80
    assert base[2]["left_value"] == base[2]["right_value"] == 80
    assert base[2]["status"] == "OK"
    assert read(hour+899.999)[0] == 80
    future = copy.copy(bars[-1])
    future[0] += 900000
    future[6] += 900000
    bars.append(future)
    bars.append(copy.copy(bars[-6]))
    assert read() == read() == base
    bars[-1][9] = "95"
    assert read()[1]["status"] == "CONFLICT"
    bars.pop()
    bars[:] = [r for r in bars if r[0] != (hour-2700)*1000]
    result = read()
    assert result[1]["value"] is None and result[2]["status"] == "MISSING"


def test_independent_book_edges():
    bands = book_bands([[99.9,1],[99.5,0],[99,1],[98,2]],[[100.1,2],[100.5,1]])
    assert bands["0.5"]["imb_pct"] == -50
    for key in ("1.0","2.0"):
        assert bands[key]["coverage"][-2:] == [True,False]
        assert bands[key]["bid_btc"] and bands[key]["ask_btc"] is None
        assert bands[key]["imb_pct"] is None
    assert book_bands([[99,0]],[[101,0]])["1.0"]["imb_pct"] is None


def test_exact_windows_and_partial_chain(primary_bundle):
    b = primary_bundle
    b["spot_venues"]["cb_candles"].pop(4)
    b["onchain_macro"]["coinmetrics"]["data"].pop(2)
    b["onchain_macro"]["stablecoins"].pop(-20)
    b["deribit_options"]["options"]["result"][0].pop("open_interest")
    b["okx_market"]["oi"]["data"][0].pop("oiUsd",None)
    s = _build(b)["sections"]
    assert s["spot_flow"]["spot_flow.coinbase_vs_binance.premium_24h_avg_bps"]["value"] is None
    assert s["onchain"]["onchain.coinmetrics.mvrv_30d_pct"]["value"] is None
    assert s["flows"]["flows.defillama.stablecoin_change_7d_pct"]["value"] == 0.257
    assert s["flows"]["flows.defillama.stablecoin_change_30d_pct"]["value"] is None
    assert s["derivs"]["derivs.deribit.opt_total_oi_contracts"]["value"] is None
    assert s["derivs"]["derivs.okx.oi_usd"]["epistemic_class"] == "DERIVED"
    assert realized_vol_30d([100]*394)==(0,None)
    assert realized_vol_30d([100]*395)==(0,100)


def test_funding_and_native_provenance(primary_bundle):
    raw = primary_bundle["okx_market"]
    raw["taker_15m"]["data"] = []
    hist = raw["funding_hist"]["data"] = [
        dict(fundingTime=(int(NOW_TS)//28800-i)*28800000, fundingRate=0.01, realizedRate=0) for i in range(100)]
    def read():
        return collect_okx_market(NOW_TS,load_contract(),raw_override=raw)[1]["derivs"]
    data = read()
    assert "native_fallback" in data["derivs.okx.perp_cvd_1h_btc"]["source"]
    assert data["derivs.okx.funding_8h_pctl"]["status"]=="OK"
    assert data["derivs.okx.funding_8h_pctl"]["value"] == 100
    hist[-1].pop("realizedRate")
    assert read()["derivs.okx.funding_8h_pctl"]["status"] == "MISSING"
    hist[-1]["realizedRate"] = 0
    hist.append(dict(hist[-1],realizedRate=0.02))
    assert read()["derivs.okx.funding_8h_pctl"]["status"]=="CONFLICT"
    del hist[15:]
    assert read()["derivs.okx.funding_8h_pctl"]["value"] is None


def test_bad_input_isolated_and_validation(primary_bundle):
    primary_bundle["okx_market"]["spot_ticker"]["data"] = [7]
    p = _build(primary_bundle)
    assert p["spokes"]["okx_market"]["status"] == "OFFLINE"
    assert p["sections"]["spot_flow"]["spot_flow.binance.spot_usd"]["status"] == "OK"
    assert not validate_packet(p)
    row = p["sections"]["spot_flow"]["spot_flow.binance.spot_usd"]
    row["value"] = []
    assert not validate_packet(p)
    row["value"] = None
    p["metrics_index"]["bad"] = "/sections/nope"
    p["cross_checks"][0]["left_key"] = "bad"
    assert len(validate_packet(p)) >= 3
