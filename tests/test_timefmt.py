"""Tests for pinned UTC and SGT formatting and timestamp parsing."""

from __future__ import annotations

from btc_packet_hub.timefmt import (
    age_hours,
    epoch_seconds,
    parse_iso_utc,
    to_display_dual,
    to_iso_sgt,
    to_iso_utc,
)


def test_pinned_utc_and_sgt_formatting() -> None:
    ts = 1797902482  # 2026-12-22 01:21:22 UTC / 09:21:22 SGT
    assert to_iso_utc(ts) == "2026-12-22T01:21:22Z"
    assert to_iso_sgt(ts) == "2026-12-22T09:21:22+08:00"
    dual = to_display_dual(ts)
    assert dual == "2026-12-22 01:21:22 UTC / 2026-12-22 09:21:22 SGT"
    assert "GMT" not in dual
    assert "local" not in dual.lower()


def test_ms_and_sec_epoch_normalization() -> None:
    assert epoch_seconds(1797911361790, allow_ms=True) == 1797911361.79
    assert epoch_seconds(1797902418, allow_ms=True) == 1797902418.0
    assert epoch_seconds(True) is None
    assert epoch_seconds(0) is None
    assert epoch_seconds(float("nan")) is None


def test_parse_iso_rejects_naive_timestamps() -> None:
    assert parse_iso_utc("2026-12-22T03:54:07Z") == 1797911647.0
    assert parse_iso_utc("2026-12-21") == 1797811200.0
    assert parse_iso_utc("2026-12-22T03:54:07") is None  # naive disallowed
    assert age_hours(1797902400.0, 1797909600.0) == 2.0
