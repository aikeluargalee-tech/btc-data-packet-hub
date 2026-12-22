"""Tests for P0/P1 industrial hardening: retries, size cap, digests, content_hash, domain bounds."""

from __future__ import annotations

import io
import json
import urllib.error
from pathlib import Path

from btc_packet_hub.fetcher import fetch_json_with_meta, write_json_atomic
from btc_packet_hub.normalize import build_master_packet, fetch_and_build


class _FakeResp(io.BytesIO):
    def __init__(self, data: bytes, status: int = 200) -> None:
        super().__init__(data)
        self.status = status

    def __enter__(self) -> "_FakeResp":
        return self

    def __exit__(self, *args) -> None:
        self.close()


def test_fetcher_retries_transient_503_and_returns_sha256(monkeypatch) -> None:
    calls = {"n": 0}
    payload = json.dumps({"ok": True}).encode("utf-8")

    def fake_urlopen(req, timeout=15):
        calls["n"] += 1
        if calls["n"] < 2:
            raise urllib.error.HTTPError(req.full_url, 503, "Service Unavailable", None, None)
        return _FakeResp(payload, 200)

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    data, err, digest = fetch_json_with_meta(
        "https://example.com/feed.json",
        max_attempts=3,
        backoff_base_s=0.0,
    )
    assert err is None and data == {"ok": True}
    assert calls["n"] == 2
    assert isinstance(digest, str) and digest.startswith("sha256:")


def test_fetcher_no_retry_on_404(monkeypatch) -> None:
    calls = {"n": 0}

    def fake_urlopen(req, timeout=15):
        calls["n"] += 1
        raise urllib.error.HTTPError(req.full_url, 404, "Not Found", None, None)

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    data, err, digest = fetch_json_with_meta(
        "https://example.com/missing.json",
        max_attempts=3,
        backoff_base_s=0.0,
    )
    assert data is None and err == "HTTP 404" and digest is None
    assert calls["n"] == 1


def test_fetcher_enforces_max_bytes(monkeypatch) -> None:
    big = b'{"x":"' + (b"a" * 500) + b'"}'
    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=15: _FakeResp(big, 200))
    data, err, digest = fetch_json_with_meta(
        "https://example.com/big.json",
        max_bytes=128,
        max_attempts=1,
    )
    assert data is None and digest is None and "max_bytes" in (err or "")


def test_content_hash_stable_and_pack_no_preserved_when_unchanged(tmp_path: Path) -> None:
    fix = Path(__file__).resolve().parent / "fixtures"
    out = tmp_path / "master_packet_v1.json"

    p1 = fetch_and_build(offline_dir=fix, existing_out_path=out, now_ts=1797912000.0)
    write_json_atomic(out, p1)
    assert p1["pack_no"] == 1 and p1["upstream_unchanged"] is False

    # Same fixtures, later build clock -> identical content_hash, unchanged=True, pack_no stays 1.
    p2 = fetch_and_build(offline_dir=fix, existing_out_path=out, now_ts=1797915600.0)
    assert p2["content_hash"] == p1["content_hash"]
    assert p2["upstream_unchanged"] is True
    assert p2["pack_no"] == 1
    assert p2["last_data_change_utc"] == p1["last_data_change_utc"]
    assert p2["generated_at_utc"] != p1["generated_at_utc"]


def test_domain_bounds_mark_corrupt_values_conflict(clone_raw: dict) -> None:
    clone_raw["p02"]["structure"]["d1"]["rsi14"] = 142.0
    clone_raw["p02"]["onchain"]["sopr"] = 42.0
    clone_raw["p17"]["snapshot"]["funding_rate"] = 9.5
    clone_raw["p17"]["snapshot"]["price"] = -10.0

    pkt = build_master_packet(
        p02_payload=clone_raw["p02"],
        p17_payload=clone_raw["p17"],
        now_ts=1797912000.0,
        include_p03=False,
    )
    assert pkt["sections"]["structure"]["structure.nav.d1_rsi14"]["status"] == "CONFLICT"
    assert pkt["sections"]["onchain"]["onchain.nav_algoros.sopr"]["status"] == "CONFLICT"
    assert pkt["sections"]["derivs"]["derivs.p17.funding_8h_pct"]["status"] == "CONFLICT"
    assert pkt["sections"]["spot_flow"]["spot_flow.p17.price_usd"]["status"] == "CONFLICT"
