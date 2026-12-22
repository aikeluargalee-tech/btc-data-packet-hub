"""Shared pytest fixtures for btc-data-packet-hub."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
# Matches P02 built_ts + ~20m so default fixture tests represent a fresh window.
FRESH_NOW_TS = 1797912000.0  # 2026-12-22 04:00:00 UTC / 12:00:00 SGT


def _load(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES_DIR / name).read_text(encoding="utf-8-sig"))


@pytest.fixture
def fixtures_raw() -> dict[str, dict[str, Any]]:
    return {
        "p02": _load("p02_metrics.json"),
        "p17": _load("p17_latest.json"),
        "p07_status": _load("p07_collector_status.json"),
        "p07_health": _load("p07_source_health.json"),
        "p07_latest": _load("p07_latest_news.json"),
        "p03_pack": _load("p03_pack.json"),
        "p03_metrics": _load("p03_metrics.json"),
    }


@pytest.fixture
def clone_raw(fixtures_raw: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return copy.deepcopy(fixtures_raw)
