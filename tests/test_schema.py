"""Schema & envelope invariant tests for M1."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from test_collectors import _build

from btc_packet_hub.cli import validate_packet
from btc_packet_hub.fetcher import validate_public_https_url

SCHEMA_PATH = Path(__file__).resolve().parents[1] / "schema" / "master_packet_v1.schema.json"


def test_jsonschema_draft_2020_12_validation(primary_bundle: dict) -> None:
    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    pkt = _build(primary_bundle)
    jsonschema.validate(instance=pkt, schema=schema)
    env_validator = jsonschema.Draft202012Validator(
        {**schema["$defs"]["metric_envelope"], "$defs": schema["$defs"]}
    )
    for sec_name, body in pkt["sections"].items():
        m_map = body["metrics"] if sec_name == "news" else body
        for k, env in m_map.items():
            errs = list(env_validator.iter_errors(env))
            assert not errs, f"Schema error in {k}: {errs[0].message}"


def test_validate_packet_passes_and_index_resolves(primary_bundle: dict) -> None:
    pkt = _build(primary_bundle)
    assert validate_packet(pkt) == []
    assert pkt["pack_no"] == 1
    bad = dict(pkt, pack_no=0)
    assert any("pack_no" in e for e in validate_packet(bad))
    assert len(pkt["metrics_index"]) >= 80
    for key, pointer in pkt["metrics_index"].items():
        assert pointer.startswith("/")
        node = pkt
        for part in pointer.lstrip("/").split("/"):
            node = node[part]
        assert isinstance(node, dict) and "value" in node and "status" in node, f"Broken index for {key}"


def test_public_https_url_guard() -> None:
    assert validate_public_https_url("https://data-api.binance.vision/api/v3/ticker/price?symbol=BTCUSDT")[0] is True
    assert validate_public_https_url("http://127.0.0.1:8787/snap")[0] is False
    assert validate_public_https_url("https://127.0.0.1:8787/snap")[0] is False
    assert validate_public_https_url("https://localhost/data.json")[0] is False
    assert validate_public_https_url("https://user:pass@example.com/data.json")[0] is False
