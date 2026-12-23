"""Only the explicitly disabled capability may be omitted from required health."""
import json

from btc_packet_hub import normalize
from btc_packet_hub.mcp_server import PacketService
from test_collectors import _build


def test_missing_exposure_is_discoverable(primary_bundle, tmp_path):
    packet = _build(primary_bundle)
    key = normalize.HEATMAP_KEY
    env = packet["sections"]["derivs"][key]
    assert env["status"] == "MISSING" and env["reason"] == normalize.HEATMAP_REASON
    assert env["unit"] == "USD" and env["source"] == "m1:optional_capability_disabled"
    assert all(env[k] is None for k in ("value", "as_of_utc", "as_of_sgt", "age_h", "cadence"))
    assert not any(key in gap for gap in packet["gaps"])
    assert packet["metrics_index"][key] == "/sections/derivs/" + key
    path = tmp_path / "packet.json"
    path.write_text(json.dumps(packet, allow_nan=False))
    service = PacketService(path, allow_dir=tmp_path)
    assert service.list_metrics(prefix="derivs.hyperliquid.", status="MISSING")["count"] == 1
    assert service.get_metric(key)["metric"] == env
    assert service.get_snapshot("derivs")["data"][key] == env
    assert service.get_health()["hub_status"] == packet["hub_status"]
    assert not normalize.disabled_heatmap(key+"x", env)
    for change in (dict(reason="offline"), dict(status="CONFLICT"), dict(source="provider"),
                   dict(value=0), dict(as_of_utc=packet["generated_at_utc"])):
        assert not normalize.disabled_heatmap(key, {**env, **change})


def test_real_failures_remain_gaps(primary_bundle, monkeypatch):
    original = normalize.make_metric
    for status in ("MISSING", "CONFLICT"):
        def failed(**kwargs):
            return {**original(**kwargs), "status": status, "reason": "feed_error"}

        monkeypatch.setattr(normalize, "make_metric", failed)
        packet = _build(primary_bundle)
        assert normalize.HEATMAP_KEY + ":" + status in packet["gaps"]
        assert packet["hub_status"] != "OK" and not packet["complete"]
