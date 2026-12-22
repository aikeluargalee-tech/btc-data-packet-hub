"""Read-only HTTP and local-fixture JSON loader with public-HTTPS validation."""

from __future__ import annotations

import ipaddress
import json
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from btc_packet_hub.timefmt import UTC
import datetime as dt

HTTP_TIMEOUT_S = 15
USER_AGENT = "btc-data-packet-hub/1.0 (+https://github.com/aikeluargalee-tech/btc-data-packet-hub)"


def validate_public_https_url(url: str | None) -> tuple[bool, str | None]:
    """Allow only public HTTPS URLs (blocks http, loopback, private/link-local IPs, credentials)."""
    if not isinstance(url, str) or not url.strip():
        return False, "Empty URL"
    parsed = urllib.parse.urlparse(url.strip())
    if parsed.scheme.lower() != "https":
        return False, "Rejected non-HTTPS URL"
    host = (parsed.hostname or "").strip().lower()
    if not host:
        return False, "Rejected URL without hostname"
    if host in ("localhost", "localhost.localdomain") or host.endswith(".local"):
        return False, "Rejected loopback or local hostname"
    if parsed.username or parsed.password:
        return False, "Rejected URL with embedded credentials"
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return True, None
    if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
        return False, "Rejected non-public IP address"
    return True, None


def fetch_json_url(
    url: str,
    *,
    timeout_s: int = HTTP_TIMEOUT_S,
    cache_bust: bool = True,
) -> tuple[dict[str, Any] | None, str | None]:
    ok, url_err = validate_public_https_url(url)
    if not ok:
        return None, url_err
    target = url.strip()
    if cache_bust:
        sep = "&" if "?" in target else "?"
        target = f"{target}{sep}_cb={int(dt.datetime.now(UTC).timestamp())}"
    req = urllib.request.Request(
        target,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
            "Cache-Control": "no-cache",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            status = getattr(resp, "status", 200)
            if status != 200:
                return None, f"HTTP {status}"
            raw = resp.read().decode("utf-8-sig")
    except urllib.error.HTTPError as exc:
        return None, f"HTTP {exc.code}"
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return None, f"Network error: {exc}"
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        return None, f"Invalid JSON: {exc.msg}"
    if not isinstance(parsed, dict):
        return None, "Expected top-level JSON object"
    return parsed, None


def read_json_file(path: Path) -> tuple[dict[str, Any] | None, str | None]:
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        return None, f"File error: {exc}"
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        return None, f"Invalid JSON: {exc.msg}"
    if not isinstance(parsed, dict):
        return None, "Expected top-level JSON object"
    return parsed, None


def write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)
