"""Reduced CryptoKeyhole derived fixture, no exchange feeds or page markup.
https://cryptokeyhole.com/bitcoin-liquidation-heatmap/ CC BY 4.0
https://creativecommons.org/licenses/by/4.0/ · reduced to nearest pair.
"""
import json
from pathlib import Path

from btc_packet_hub import keyhole as ck, normalize, freshness
from btc_packet_hub.cli import validate_packet
from btc_packet_hub.mcp_server import PacketService

T = 1798081200
S = dict(p=47523, u=9518035, s="S", d=.86)
L = dict(p=46364, u=3925004, s="L", d=-1.59)


def html(**changes):
    j = dict(coin="BTC", range="24h", t=T, price=47116, near=[S,L], far=[],
             big=dict(S=[S], L=[L]), tot=dict(S=S["u"], L=L["u"]))
    j["from"] = T-86400
    j.update(changes)
    return ('<ct-updated>24 Dec 2026, 03:00 UTC</ct-updated><script class="lq-scene">'
            + json.dumps(j) + '</script>')


def sample(age=60, prev=None, page=None):
    return ck.collect(prev, reader=lambda: html() if page is None else page, clock=lambda:T+age)


def test_fail_closed():
    for page in ["", html()*2, html(price=True), html(price=float("nan")), html(t=T+1),
                 html(near=[S,L,S]), html(near=[L,dict(S,s="L")]), html(near=[L,dict(S,u=-1)]),
                 html(near=[L,dict(S,p=70000)]), html(far=[dict(S,u=42)]), html(coin="ETH")]:
        e = sample(page=page)
        assert e["status"] == "CONFLICT" and e["value"] is None and e["reason"] == "invalid_model"
        assert e.get("reason_detail")
    assert sample(page=html(near=[S,L,S]))["reason_detail"] == "dup_price"
    assert sample(page=html(near=[L,dict(S,s="L")]))["reason_detail"] == "side_mismatch"
    assert sample(page=html(near=[L,dict(S,u=-1)]))["reason_detail"] == "bad_usd"
    assert sample(page=html(near=[L,dict(S,p=70000)]))["reason_detail"] == "pct_out_of_range"
    assert sample(page=html(price=True))["reason_detail"] == "bad_reference"
    assert sample(-1)["status"] == "CONFLICT"
    assert sample(901)["status"] == "STALE" and sample(901)["value"] is None
    assert sample(900)["status"] == "OK"
    assert sample(prev=dict(sample(),reference_usd=1))["reason"] == "same_clock_revision"
    assert ck.collect(reader=lambda:1/0)["status"] == "MISSING"


def test_packet(monkeypatch, tmp_path):
    path = tmp_path/"packet.json"
    bundle = json.loads(Path("tests/fixtures/primary_bundle.json").read_text())
    def build(e):
        return normalize.build_master_packet(model_reader=lambda:e, now_ts=T+60,
            binance_raw=bundle["binance_spot"], spot_venues_raw={}, okx_raw={},
            deribit_raw={}, network_raw={}, onchain_macro_raw={}, news_raw={})
    pkt = build(sample())
    assert not validate_packet(pkt)
    assert not any(ck.KEY in g for g in build(sample(-1))["gaps"])
    metric = pkt["sections"]["derivs"][ck.KEY]
    assert metric["value"][0][:3] == ["long", 46364, 3925004]
    def digest(e):
        return normalize.compute_content_hash({"derivs":{ck.KEY:e}}, {})
    assert digest(metric) == digest(sample(120,metric))
    for change in [dict(status="STALE"), dict(as_of_utc="new")]:
        assert digest(metric) != digest(dict(metric, **change))
    path.write_text(json.dumps(pkt))
    service = PacketService(path, allow_dir=tmp_path)
    for age,status in [(900,"OK"), (901,"STALE"), (-1,"CONFLICT")]:
        monkeypatch.setattr(freshness.time,"time",lambda:T+age)
        assert service.list_metrics(prefix=ck.KEY,status=status)["count"] == 1
        for e in [service.get_metric(ck.KEY)["metric"], service.get_snapshot("derivs")["data"][ck.KEY]]:
            assert e["status"] == status and bool(e["value"]) == (age<=900 and age>=0)
    assert json.loads(path.read_text()) == pkt


def test_live_entry_with_recorded_read(monkeypatch, tmp_path, capsys):
    from btc_packet_hub import cli
    path = tmp_path / "packet.json"
    real = normalize.build_master_packet
    def isolated(**kw):
        return real(binance_raw={}, spot_venues_raw={}, okx_raw={}, deribit_raw={},
                    network_raw={}, onchain_macro_raw={}, news_raw={}, **kw)
    monkeypatch.setattr(normalize, "build_master_packet", isolated)
    original = ck.collect
    monkeypatch.setattr(ck, "collect", lambda prior: original(prior, reader=html, clock=lambda:T+age))
    for age in (60, 180, 901):
        packet = normalize.fetch_and_build(existing_out_path=path, now_ts=T+60)
        assert packet["pack_no"] == (2 if age == 901 else 1)
        assert packet["upstream_unchanged"] == (age == 180)
        if age == 180:
            assert packet["sections"]["derivs"][ck.KEY]["snapshot_state"] == "unchanged"
            monkeypatch.setattr(freshness.time, "time", lambda:T+901)
            assert cli.main(["get-metric", str(path), ck.KEY]) == 0
            result = json.loads(capsys.readouterr().out)
            assert result["metric"]["value"] is None and result["current"]["status"] == "STALE"
        path.write_text(json.dumps(packet))


def test_persisted_identity_across_failures():
    def missing(prev):
        return ck.collect(json.loads(json.dumps(prev)), reader=lambda:1/0, clock=lambda:T+90)

    def shifted(seconds, label):
        return html(t=T+seconds, **{"from":T+seconds-86400}).replace("03:00", label)

    first = sample()
    changed = html().replace("9518035", "9518036")
    older = shifted(-300, "02:55")
    newer = shifted(300, "03:05")
    lost = missing(first)
    assert lost["status"] == "MISSING" and missing(lost) == lost
    assert sample(prev=lost)["snapshot_state"] == "unchanged"
    assert sample(prev=lost, page=older)["reason"] == "clock_regression"
    for failed in (missing(lost), sample(901, first), sample(-1, first), sample(prev=first, page="bad")):
        assert failed["value"] is None and "reference_usd" not in failed
        revision = sample(prev=failed, page=changed)
        assert revision["reason"] == "same_clock_revision"
        blocked = missing(missing(revision))
        for page in (older, "bad", newer, html(), changed):
            blocked = sample(prev=json.loads(json.dumps(blocked)), page=page)
            assert blocked["quarantined"] and blocked["value"] is None
            assert blocked["accepted_sha256"] == first["accepted_sha256"]
            assert blocked["accepted_utc"] == first["as_of_utc"]
        recovered = sample(360, blocked, newer)
        assert recovered["snapshot_state"] == "advanced" and not recovered["quarantined"]
        assert recovered["accepted_utc"] > first["accepted_utc"]
