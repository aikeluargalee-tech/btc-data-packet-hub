"""Pinned UTC and SGT (UTC+08:00) timestamp helpers. Pure Python stdlib."""

from __future__ import annotations

import datetime as dt
import math
from typing import Any

# Pinned explicit timezones — never rely on OS/browser default timezone.
# Singapore (Asia/Singapore) has been fixed at UTC+08:00 with no DST since 1982;
# using fixed offset avoids requiring third-party tzdata on Windows/minimal containers.
UTC = dt.timezone.utc
SGT = dt.timezone(dt.timedelta(hours=8), name="SGT")


def is_finite_number(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(float(value))


def num_or_none(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        f = float(value)
        return f if math.isfinite(f) else None
    if isinstance(value, str):
        s = value.strip()
        if not s:
            return None
        try:
            f = float(s)
        except ValueError:
            return None
        return f if math.isfinite(f) else None
    return None


def int_or_none(value: Any) -> int | None:
    if not is_finite_number(value):
        return None
    f = float(value)
    return int(f) if f.is_integer() else int(round(f))


def epoch_seconds(value: Any, *, allow_ms: bool = True) -> float | None:
    """Convert Unix seconds (or Unix milliseconds when > 1e11) to float seconds."""
    n = num_or_none(value)
    if n is None or n <= 0:
        return None
    if allow_ms and n > 1e11:
        return n / 1000.0
    return n


def parse_iso_utc(value: Any) -> float | None:
    """Parse timezone-aware ISO-8601 string (or YYYY-MM-DD date -> 00:00:00Z) to Unix seconds."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if len(text) == 10 and text[4] == "-" and text[7] == "-":
        try:
            d = dt.date.fromisoformat(text)
        except ValueError:
            return None
        return dt.datetime(d.year, d.month, d.day, tzinfo=UTC).timestamp()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = dt.datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(UTC).timestamp()


def to_iso_utc(ts: float | int | None) -> str | None:
    if ts is None or not is_finite_number(ts):
        return None
    return dt.datetime.fromtimestamp(float(ts), tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def to_iso_sgt(ts: float | int | None) -> str | None:
    if ts is None or not is_finite_number(ts):
        return None
    return dt.datetime.fromtimestamp(float(ts), tz=SGT).strftime("%Y-%m-%dT%H:%M:%S+08:00")


def to_display_dual(ts: float | int | None) -> str | None:
    if ts is None or not is_finite_number(ts):
        return None
    u = dt.datetime.fromtimestamp(float(ts), tz=UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
    s = dt.datetime.fromtimestamp(float(ts), tz=SGT).strftime("%Y-%m-%d %H:%M:%S SGT")
    return f"{u} / {s}"


def age_hours(ts: float | None, now_ts: float) -> float | None:
    if ts is None or not is_finite_number(ts) or not is_finite_number(now_ts):
        return None
    return round((float(now_ts) - float(ts)) / 3600.0, 2)
