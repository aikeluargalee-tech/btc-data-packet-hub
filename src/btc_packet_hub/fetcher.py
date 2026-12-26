"""Read-only HTTP and local-fixture loader with public-HTTPS validation,
bounded retries/backoff, response size cap, and SHA-256 payload digests.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import ipaddress
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from btc_packet_hub.timefmt import UTC

HTTP_TIMEOUT_S = 12
MAX_RESPONSE_BYTES = 8_000_000
MAX_ATTEMPTS = 3
BACKOFF_BASE_S = 0.5
RETRYABLE_HTTP_CODES = frozenset({429, 500, 502, 503, 504})
USER_AGENT = "M1-BTC-Master-Packet-Hub/1.0 (+https://github.com/aikeluargalee-tech/M1-btc-master-data-packet-hub)"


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


def sha256_prefixed(raw_bytes: bytes) -> str:
    return f"sha256:{hashlib.sha256(raw_bytes).hexdigest()}"


def combine_digests(digests: list[str | None]) -> str | None:
    parts = [d for d in digests if isinstance(d, str) and d]
    if not parts:
        return None
    if len(parts) == 1:
        return parts[0]
    return sha256_prefixed("|".join(parts).encode("utf-8"))


def fetch_bytes_with_meta(
    url: str,
    *,
    timeout_s: int = HTTP_TIMEOUT_S,
    cache_bust: bool = False,
    max_attempts: int = MAX_ATTEMPTS,
    max_bytes: int = MAX_RESPONSE_BYTES,
    backoff_base_s: float = BACKOFF_BASE_S,
    accept: str = "*/*",
) -> tuple[bytes | None, str | None, str | None]:
    """Fetch public HTTPS bytes with retry/backoff, size cap, and sha256 digest."""
    ok, url_err = validate_public_https_url(url)
    if not ok:
        return None, url_err, None

    target = url.strip()
    if cache_bust:
        sep = "&" if "?" in target else "?"
        target = f"{target}{sep}_cb={int(dt.datetime.now(UTC).timestamp())}"

    last_err: str | None = None
    attempts = max(1, int(max_attempts))

    for attempt in range(1, attempts + 1):
        req = urllib.request.Request(
            target,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": accept,
                "Cache-Control": "no-cache",
            },
            method="GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                status = getattr(resp, "status", 200)
                if status != 200:
                    last_err = f"HTTP {status}"
                    if status in RETRYABLE_HTTP_CODES and attempt < attempts:
                        time.sleep(backoff_base_s * (2 ** (attempt - 1)))
                        continue
                    return None, last_err, None
                buf = resp.read(max_bytes + 1)
                if len(buf) > max_bytes:
                    return None, f"Response exceeds max_bytes ({max_bytes})", None
                return buf, None, sha256_prefixed(buf)
        except urllib.error.HTTPError as exc:
            last_err = f"HTTP {exc.code}"
            if exc.code in RETRYABLE_HTTP_CODES and attempt < attempts:
                time.sleep(backoff_base_s * (2 ** (attempt - 1)))
                continue
            return None, last_err, None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_err = f"Network error: {exc}"
            if attempt < attempts:
                time.sleep(backoff_base_s * (2 ** (attempt - 1)))
                continue
            return None, last_err, None

    return None, last_err or "Fetch failed", None


def fetch_json_with_meta(
    url: str,
    *,
    timeout_s: int = HTTP_TIMEOUT_S,
    cache_bust: bool = False,
    max_attempts: int = MAX_ATTEMPTS,
    max_bytes: int = MAX_RESPONSE_BYTES,
    backoff_base_s: float = BACKOFF_BASE_S,
) -> tuple[Any, str | None, str | None]:
    """Fetch JSON (object or array) with retries, size cap, and sha256 digest."""
    raw_bytes, err, digest = fetch_bytes_with_meta(
        url,
        timeout_s=timeout_s,
        cache_bust=cache_bust,
        max_attempts=max_attempts,
        max_bytes=max_bytes,
        backoff_base_s=backoff_base_s,
        accept="application/json",
    )
    if raw_bytes is None:
        return None, err, digest
    try:
        parsed = json.loads(raw_bytes.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return None, f"Invalid JSON: {exc}", digest
    return parsed, None, digest


def read_json_with_meta(
    path: Path,
    *,
    max_bytes: int = MAX_RESPONSE_BYTES,
) -> tuple[Any, str | None, str | None]:
    try:
        raw_bytes = path.read_bytes()
    except OSError as exc:
        return None, f"File error: {exc}", None
    if len(raw_bytes) > max_bytes:
        return None, f"File exceeds max_bytes ({max_bytes})", None
    digest = sha256_prefixed(raw_bytes)
    try:
        parsed = json.loads(raw_bytes.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return None, f"Invalid JSON: {exc}", digest
    return parsed, None, digest


def read_json_file(path: Path) -> tuple[dict[str, Any] | None, str | None]:
    data, err, _ = read_json_with_meta(path)
    if err:
        return None, err
    if not isinstance(data, dict):
        return None, "Expected top-level JSON object"
    return data, None


def write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)
