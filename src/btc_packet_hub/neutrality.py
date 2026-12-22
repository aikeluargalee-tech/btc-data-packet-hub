"""Zero-judgement neutrality scanner for hub-authored fields."""

from __future__ import annotations

import re
from typing import Any

# Multi-word phrases checked as substrings after normalizing underscores/hyphens to spaces.
BANNED_PHRASES: tuple[str, ...] = (
    "long buildup",
    "short buildup",
    "short covering",
    "long unwinding",
    "short squeeze",
    "we expect",
    "all hostile",
    "do not act",
    "should buy",
    "should sell",
    "extreme fear",
    "extreme greed",
)

# Single words checked on token boundaries after splitting on non-letters.
BANNED_WORDS: frozenset[str] = frozenset(
    {
        "bullish",
        "bearish",
        "bull",
        "bear",
        "buy",
        "sell",
        "cheap",
        "expensive",
        "overbought",
        "oversold",
        "likely",
        "suggests",
        "verdict",
        "hostile",
        "friendly",
        "favorable",
        "unfavorable",
        "panic",
        "euphoria",
    }
)

# Factual market-microstructure compounds allowed inside technical identifiers.
# Never exempts standalone directional words like "buy", "should buy", or "buy_signal".
ALLOWED_TECHNICAL_PHRASES: tuple[str, ...] = (
    "taker buy",
    "taker sell",
)

_NON_ALPHA_RE = re.compile(r"[^a-z]+")


def find_judgement_terms(text: str) -> list[str]:
    norm = _NON_ALPHA_RE.sub(" ", text.lower()).strip()
    if not norm:
        return []
    for tech in ALLOWED_TECHNICAL_PHRASES:
        norm = f" {norm} ".replace(f" {tech} ", " ").strip()
    if not norm:
        return []
    hits: list[str] = []
    padded = f" {norm} "
    for phrase in BANNED_PHRASES:
        if f" {phrase} " in padded:
            hits.append(phrase)
    tokens = set(norm.split())
    for word in sorted(BANNED_WORDS & tokens):
        hits.append(word)
    return hits


def scan_packet_neutrality(packet: dict[str, Any]) -> list[tuple[str, list[str]]]:
    """Return list of (path, matched_terms) across hub-authored keys/values.

    Skips explicitly quarantined verbatim upstream text fields (`verbatim_upstream_text: true`).
    """
    violations: list[tuple[str, list[str]]] = []

    def check_str(path: str, text: str) -> None:
        hits = find_judgement_terms(text)
        if hits:
            violations.append((path, hits))

    for flag in packet.get("flags") or []:
        if isinstance(flag, str):
            check_str("flags[]", flag)

    for sid, sp in (packet.get("spokes") or {}).items():
        if not isinstance(sp, dict):
            continue
        for r in sp.get("reasons") or []:
            if isinstance(r, str):
                check_str(f"spokes.{sid}.reasons", r)

    for idx, xc in enumerate(packet.get("cross_checks") or []):
        if not isinstance(xc, dict):
            continue
        for fld in ("id", "reason"):
            val = xc.get(fld)
            if isinstance(val, str):
                check_str(f"cross_checks[{idx}].{fld}", val)

    sections = packet.get("sections") or {}
    for sec_name, sec_body in sections.items():
        metrics_map = sec_body.get("metrics") if (sec_name == "news" and isinstance(sec_body, dict)) else sec_body
        if not isinstance(metrics_map, dict):
            continue
        for mkey, env in metrics_map.items():
            check_str(f"sections.{sec_name}:key:{mkey}", mkey)
            if not isinstance(env, dict):
                continue
            for fld in ("unit", "scope", "reason"):
                val = env.get(fld)
                if isinstance(val, str):
                    check_str(f"{mkey}.{fld}", val)
            for note in env.get("notes") or []:
                if isinstance(note, str):
                    check_str(f"{mkey}.notes", note)
            if not env.get("verbatim_upstream_text") and isinstance(env.get("value"), str):
                check_str(f"{mkey}.value", env["value"])

    return violations
