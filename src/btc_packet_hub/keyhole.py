"""Optional current BTC model. No historical windows or exchange observations."""
import datetime as dt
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
UA = "M1-BTC-Packet/1.0 (+https://github.com/aikeluargalee-tech/btc-master-data-packet-hub)"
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
        raise ValueError("duplicate")
    return dict(pairs)


def parse(html):
    raw, = re.findall('class="lq-scene">(.*?)</script>', html, re.S)
    j = json.loads(raw, object_pairs_hook=unique)
    t, ref = j["t"], j["price"]
    stamp, = re.findall("<ct-updated>([^<]+)</ct-updated>", html)
    if (j["coin"] != "BTC" or j["range"] != "24h" or type(t) != int or t % 300
            or t <= 0 or j["from"] != t - 86400
            or dt.datetime.strptime(stamp, "%d %b %Y, %H:%M UTC").replace(tzinfo=dt.timezone.utc).timestamp() != t
            or not is_finite_number(ref) or not 0 < ref <= 1e8):
        raise ValueError("header")
    if any(type(j[k]) != list for k in ("near", "far")):
        raise ValueError("rows")
    rows = j["near"] + j["far"]
    if not 2 <= len(rows) <= 100:
        raise ValueError("count")
    levels = []
    seen = set()
    for row in rows:
        p, u, side, d = (row[k] for k in ("p", "u", "s", "d"))
        if not all(is_finite_number(x) for x in (p, u, d)):
            raise ValueError("number")
        pct = (p / ref - 1) * 100
        if (p in seen or not 0 < u <= 1e14 or not 0 < abs(pct) <= 15.000000001
                or side != ("S" if pct > 0 else "L") or d*pct <= 0 or abs(pct-d) > .011):
            raise ValueError("level")
        seen.add(p)
        levels.append(["short" if side == "S" else "long", p, u, round(pct, 6)])
    for side in ("S", "L"):
        group = [r for r in rows if r["s"] == side]
        total = j["tot"][side]
        if (not is_finite_number(total) or not sum(r["u"] for r in group) <= total <= 1e14
                or not isinstance(j["big"][side], list) or not j["big"][side]
                or any(r not in group or r["u"] != max(x["u"] for x in group) for r in j["big"][side])):
            raise ValueError("aggregate")
    for row in levels:
        peers = [x for x in levels if x[0] == row[0]]
        row.extend([abs(row[1]-ref) == min(abs(x[1]-ref) for x in peers),
                    row[2] == max(x[2] for x in peers)])
    return t, ref, sorted(levels)


def collect(previous=None, *, reader=fetch, clock=time.time):
    env = make_metric(value=None, unit="USD", source=SOURCE, epistemic_class="ESTIMATED",
                      as_of_ts=None, now_ts=clock(), max_age_h=.25, scope=SCOPE,
                      cadence="ck_model", missing_reason="source_unavailable",
                      notes=["CryptoKeyhole " + URL, "CC BY 4.0 " + LICENSE,
                             "Normalized. Distance from provider reference, not synchronized Binance spot.",
                             "Rows: side, price USD, modeled USD, signed distance %, nearest, largest.",
                             "Current only. 7D and 30D unverified."])
    try:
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
        state = "first"
        if (isinstance(previous, dict) and previous.get("reason") == "same_clock_revision"
                and previous.get("as_of_utc") == env["as_of_utc"]):
            return dict(env, status="CONFLICT", reason="same_clock_revision")
        if isinstance(previous, dict) and previous.get("value"):
            old = previous["as_of_utc"]
            if old > env["as_of_utc"]:
                return dict(env, status="CONFLICT", reason="clock_regression")
            state = "unchanged" if old == env["as_of_utc"] else "advanced"
            if state == "unchanged" and (levels != previous["value"] or ref != previous["reference_usd"]):
                return dict(env, status="CONFLICT", reason="same_clock_revision")
        return dict(env, value=levels, reference_usd=ref, status="OK", reason=None, snapshot_state=state)
    except Exception as exc:
        if env.get("received_utc"):
            return dict(env, status="CONFLICT", reason="invalid_model")
        return dict(env, reason="source_unavailable_" + str(getattr(exc, "code", type(exc).__name__)))
