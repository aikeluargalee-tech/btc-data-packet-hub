"""Optional current BTC model. No historical windows or exchange observations."""
import datetime as dt
import hashlib
import json
import re
import time
import urllib.request
import urllib.robotparser

from .envelope import make_metric
from .fetcher import validate_public_https_url
from .timefmt import is_finite_number, to_iso_utc, to_iso_sgt

KEY = "derivs.cryptokeyhole.btc_model"
URL = "https://cryptokeyhole.com/bitcoin-liquidation-heatmap/"
LICENSE = "https://creativecommons.org/licenses/by/4.0/"
UA = "M1-BTC-Packet/1.0 (+https://github.com/aikeluargalee-tech/M1-btc-master-data-packet-hub)"
SCOPE = "BTC perpetual OI model (Binance, Bybit, Bitget, OKX), within ±15%"
SOURCE = "cryptokeyhole:" + URL


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise ValueError("redirect")


def read(url):
    if not validate_public_https_url(url)[0]:
        raise ValueError("url")
    request = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.build_opener(NoRedirect()).open(request, timeout=8) as r:
        data = r.read(1000001)
        if r.status != 200 or not 0 < len(data) <= 1000000:
            raise ValueError("response")
        return data.decode("utf-8-sig")


def fetch():
    rules = urllib.robotparser.RobotFileParser()
    robots = read("https://cryptokeyhole.com/robots.txt")
    if "user-agent:" not in robots.lower():
        raise ValueError("robots")
    rules.parse(robots.splitlines())
    if not rules.can_fetch(UA, URL):
        raise PermissionError("robots")
    return read(URL)


def unique(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError("dup_key")
    return dict(pairs)


def parse(html):
    found_scene = re.findall('class="lq-scene">(.*?)</script>', html, re.S)
    if len(found_scene) != 1:
        raise ValueError("schema_mismatch")
    j = json.loads(found_scene[0], object_pairs_hook=unique)
    t, ref = j["t"], j["price"]
    found_stamp = re.findall("<ct-updated>([^<]+)</ct-updated>", html)
    if len(found_stamp) != 1:
        raise ValueError("schema_mismatch")
    stamp = found_stamp[0]
    if j["coin"] != "BTC" or j["range"] != "24h" or type(t) != int or t % 300 or t <= 0 or j["from"] != t - 86400:
        raise ValueError("schema_mismatch")
    if dt.datetime.strptime(stamp, "%d %b %Y, %H:%M UTC").replace(tzinfo=dt.timezone.utc).timestamp() != t:
        raise ValueError("timestamp_mismatch")
    if not is_finite_number(ref) or not 0 < ref <= 1e8:
        raise ValueError("bad_reference")
    if any(type(j[k]) != list for k in ("near", "far")):
        raise ValueError("schema_mismatch")
    rows = j["near"] + j["far"]
    if not 2 <= len(rows) <= 100:
        raise ValueError("schema_mismatch")
    levels = []
    seen = set()
    for row in rows:
        p, u, side, d = (row[k] for k in ("p", "u", "s", "d"))
        if not all(is_finite_number(x) for x in (p, u, d)):
            raise ValueError("schema_mismatch")
        pct = (p / ref - 1) * 100
        if p in seen:
            raise ValueError("dup_price")
        if not 0 < u <= 1e14:
            raise ValueError("bad_usd")
        if not 0 < abs(pct) <= 15.000000001:
            raise ValueError("pct_out_of_range")
        if side != ("S" if pct > 0 else "L"):
            raise ValueError("side_mismatch")
        if d * pct <= 0 or abs(pct - d) > .011:
            raise ValueError("distance_mismatch")
        seen.add(p)
        levels.append(["short" if side == "S" else "long", p, u, round(pct, 6)])
    for side in ("S", "L"):
        group = [r for r in rows if r["s"] == side]
        total = j["tot"][side]
        if (not is_finite_number(total) or not sum(r["u"] for r in group) <= total <= 1e14
                or not isinstance(j["big"][side], list) or not j["big"][side]
                or any(r not in group or r["u"] != max(x["u"] for x in group) for r in j["big"][side])):
            raise ValueError("aggregate_mismatch")
    for row in levels:
        peers = [x for x in levels if x[0] == row[0]]
        row.extend([abs(row[1]-ref) == min(abs(x[1]-ref) for x in peers),
                    row[2] == max(x[2] for x in peers)])
    return t, ref, sorted(levels)


def fingerprint(ref, levels):
    # Sorted model rows only. Normalize equivalent JSON integer/float spellings.
    def number(x):
        return int(x) if type(x) is float and x.is_integer() else x
    rows = sorted([number(x) for x in row] for row in levels)
    data = json.dumps([number(ref), rows], separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode()).hexdigest()


def collect(previous=None, *, reader=fetch, clock=time.time):
    env = make_metric(value=None, unit="USD", source=SOURCE, epistemic_class="ESTIMATED",
                      as_of_ts=None, now_ts=clock(), max_age_h=.25, scope=SCOPE,
                      cadence="ck_model", missing_reason="source_unavailable",
                      notes=["CryptoKeyhole " + URL, "CC BY 4.0 " + LICENSE,
                             "Normalized. Distance from provider reference, not synchronized Binance spot.",
                             "Rows: side, price USD, modeled USD, signed distance %, nearest, largest.",
                             "Current only. 7D and 30D unverified."])
    try:
        # Carry only the accepted identity and quarantine through every failure.
        if isinstance(previous, dict):
            for field in ("accepted_utc", "accepted_sha256", "quarantined"):
                if field in previous:
                    env[field] = previous[field]
            if previous.get("value") and previous.get("status") == "OK":
                saved = fingerprint(previous["reference_usd"], previous["value"])
                env.setdefault("accepted_utc", previous["as_of_utc"])
                if env.setdefault("accepted_sha256", saved) != saved:
                    env["quarantined"] = True
            elif previous.get("reason") == "same_clock_revision":
                env.setdefault("accepted_utc", previous["as_of_utc"])
                env["quarantined"] = True
        html = reader()
        now = clock()
        env.update(received_utc=to_iso_utc(now), received_sgt=to_iso_sgt(now))
        t, ref, levels = parse(html)
        env.update(as_of_utc=to_iso_utc(t), as_of_sgt=to_iso_sgt(t),
                   expires_utc=to_iso_utc(t+900), expires_sgt=to_iso_sgt(t+900),
                   age_h=round((now-t)/3600, 6))
        if t > now:
            return dict(env, status="CONFLICT", reason="future_model")
        if now-t > 900:
            return dict(env, status="STALE", reason="expired_model")
        digest = fingerprint(ref, levels)
        old = env.get("accepted_utc")
        state = "first"
        if old:
            if old > env["as_of_utc"]:
                return dict(env, status="CONFLICT", reason="clock_regression")
            state = "unchanged" if old == env["as_of_utc"] else "advanced"
            if state == "unchanged" and (env.get("quarantined") or digest != env.get("accepted_sha256")):
                return dict(env, status="CONFLICT", reason="same_clock_revision", quarantined=True)
        env.update(accepted_utc=env["as_of_utc"], accepted_sha256=digest, quarantined=False)
        return dict(env, value=levels, reference_usd=ref, status="OK", reason=None, snapshot_state=state)
    except Exception as exc:
        if env.get("received_utc"):
            known = {
                "dup_key", "dup_price", "bad_usd", "pct_out_of_range", "side_mismatch",
                "distance_mismatch", "aggregate_mismatch", "bad_reference",
                "timestamp_mismatch", "schema_mismatch",
            }
            detail = str(exc) if isinstance(exc, ValueError) and str(exc) in known else "schema_mismatch"
            return dict(env, status="CONFLICT", reason="invalid_model", reason_detail=detail)
        return dict(env, reason="source_unavailable_" + str(getattr(exc, "code", type(exc).__name__)))
