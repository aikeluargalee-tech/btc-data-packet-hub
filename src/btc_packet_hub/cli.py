"""Command-line interface for M1: BTC Master Data Packet Hub."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

from btc_packet_hub import PACKET_NAME, SCHEMA_VERSION
from btc_packet_hub.envelope import VALID_EPISTEMIC, VALID_STATUSES
from btc_packet_hub.fetcher import read_json_file, write_json_atomic
from btc_packet_hub.neutrality import scan_packet_neutrality
from btc_packet_hub.normalize import fetch_and_build
from btc_packet_hub.freshness import current

_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
_SGT_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+08:00$")


def validate_packet(packet: dict[str, Any]) -> list[str]:
    errs: list[str] = []
    if packet.get("schema_name") != PACKET_NAME:
        errs.append(f"schema_name must be {PACKET_NAME}")
    if packet.get("schema_version") != SCHEMA_VERSION:
        errs.append(f"schema_version must be {SCHEMA_VERSION}")
    pno = packet.get("pack_no")
    if isinstance(pno, bool) or not isinstance(pno, int) or pno < 1:
        errs.append(f"pack_no must be integer >= 1, got {pno!r}")
    ch = str(packet.get("content_hash") or "")
    if not re.match(r"^sha256:[0-9a-f]{64}$", ch):
        errs.append(f"invalid content_hash: {ch!r}")
    if not isinstance(packet.get("upstream_unchanged"), bool):
        errs.append("upstream_unchanged must be boolean")
    if not _UTC_RE.match(str(packet.get("last_data_change_utc") or "")):
        errs.append("invalid last_data_change_utc format")
    if not _SGT_RE.match(str(packet.get("last_data_change_sgt") or "")):
        errs.append("invalid last_data_change_sgt format")
    if not _UTC_RE.match(str(packet.get("generated_at_utc") or "")):
        errs.append("invalid generated_at_utc format")
    if not _SGT_RE.match(str(packet.get("generated_at_sgt") or "")):
        errs.append("invalid generated_at_sgt format")
    if packet.get("hub_status") not in ("OK", "DEGRADED", "OFFLINE"):
        errs.append(f"invalid hub_status: {packet.get('hub_status')}")
    if packet.get("non_blending_policy") != "STRICT_SEPARATE_VENDORS":
        errs.append("non_blending_policy must be STRICT_SEPARATE_VENDORS")

    sections = packet.get("sections") or {}
    expected = {}
    for sec_name, body in sections.items():
        m_map = body.get("metrics") if (sec_name == "news" and isinstance(body, dict)) else body
        if not isinstance(m_map, dict):
            errs.append(f"section {sec_name} metrics map invalid")
            continue
        for k, env in m_map.items():
            if k in expected:
                errs.append(f"duplicate metric {k}")
            prefix = "news/metrics" if sec_name == "news" else sec_name
            expected[k] = f"/sections/{prefix}/{k}"
            if not isinstance(env, dict):
                errs.append(f"{k}: envelope is not an object")
                continue
            for req in ("value", "unit", "source", "epistemic_class", "as_of_utc", "as_of_sgt", "age_h", "status"):
                if req not in env:
                    errs.append(f"{k}: missing field {req}")
            if env.get("epistemic_class") not in VALID_EPISTEMIC:
                errs.append(f"{k}: invalid epistemic_class {env.get('epistemic_class')}")
            if env.get("status") not in VALID_STATUSES:
                errs.append(f"{k}: invalid status {env.get('status')}")
            if env.get("as_of_utc") is not None and not _UTC_RE.match(str(env["as_of_utc"])):
                errs.append(f"{k}: bad as_of_utc {env['as_of_utc']}")
            if env.get("as_of_sgt") is not None and not _SGT_RE.match(str(env["as_of_sgt"])):
                errs.append(f"{k}: bad as_of_sgt {env['as_of_sgt']}")
            if env.get("status") == "OK" and (env.get("value") is None or not env.get("as_of_utc")):
                errs.append(f"{k}: OK needs value and observation")
            if env.get("status") != "OK" and not env.get("reason"):
                errs.append(f"{k}: non-OK status requires reason")

    if expected != packet.get("metrics_index"):
        errs.append("metrics_index does not match section paths")
    for check in packet.get("cross_checks") or []:
        for side in ("left_key", "right_key"):
            if not isinstance(check, dict) or str(check.get(side)) not in expected:
                errs.append(f"broken cross-check {side}")
    for path, hits in scan_packet_neutrality(packet):
        errs.append(f"neutrality violation at {path}: {hits}")
    return errs


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="btc-packet-hub", description="M1: BTC Master Data Packet Hub CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_build = sub.add_parser("build", help="Collect primary public feeds and emit master_packet_v1.json")
    p_build.add_argument("--out", default="data/master_packet_v1.json")
    p_build.add_argument("--offline-dir", default=None)

    p_val = sub.add_parser("validate", help="Validate a generated master_packet_v1.json")
    p_val.add_argument("path")

    p_hlth = sub.add_parser("health", help="Print source health and completeness summary")
    p_hlth.add_argument("path")

    p_get = sub.add_parser("get-metric", help="Inspect one canonical metric envelope")
    p_get.add_argument("path")
    p_get.add_argument("key")

    args = parser.parse_args(argv)

    if args.cmd == "build":
        out_path = Path(args.out)
        packet = fetch_and_build(
            offline_dir=Path(args.offline_dir) if args.offline_dir else None,
            existing_out_path=out_path,
        )
        write_json_atomic(out_path, packet)
        sp_txt = " ".join(f"{k}={v['status']}" for k, v in packet["spokes"].items())
        h1m_path = out_path.parent / "history_1m.json"
        h1m_note = ""
        if h1m_path.exists():
            h1m_data, _ = read_json_file(h1m_path)
            if isinstance(h1m_data, dict):
                h1m_note = f" | 1m_bin={len(h1m_data.get('binance_btcusdt_spot_1m') or [])} 1m_okx={len(h1m_data.get('okx_btcusdt_swap_1m') or [])}"
        print(
            f"Wrote {out_path} | pack=#{packet['pack_no']} unchanged={packet['upstream_unchanged']} | "
            f"hash={packet['content_hash'][:19]} | {packet['generated_display']} | "
            f"hub={packet['hub_status']} complete={packet['complete']} metrics={len(packet['metrics_index'])}{h1m_note} | {sp_txt}"
        )
        return 0

    if args.cmd == "validate":
        data, err = read_json_file(Path(args.path))
        if data is None:
            print(f"ERROR: {err}", file=sys.stderr)
            return 2
        errs = validate_packet(data)
        if errs:
            for e in errs:
                print(f"FAIL: {e}", file=sys.stderr)
            return 1
        print(
            f"OK: {args.path} valid | pack=#{data['pack_no']} | metrics={len(data['metrics_index'])} | "
            f"{data['generated_display']} | hub={data['hub_status']}"
        )
        return 0

    if args.cmd == "health":
        data, err = read_json_file(Path(args.path))
        if data is None:
            print(f"ERROR: {err}", file=sys.stderr)
            return 2
        summary = {
            "current": current(data),
            "hub_name": data.get("hub_name"),
            "pack_no": data.get("pack_no"),
            "generated_display": data.get("generated_display"),
            "hub_status": data.get("hub_status"),
            "complete": data.get("complete"),
            "gaps_count": len(data.get("gaps") or []),
            "spokes": {
                sid: {
                    "status": sp.get("status"),
                    "age_h": sp.get("age_h"),
                    "max_age_h": sp.get("max_age_h"),
                    "counts": sp.get("metrics_counts"),
                    "reasons": sp.get("reasons"),
                }
                for sid, sp in (data.get("spokes") or {}).items()
            },
        }
        print(json.dumps(summary, indent=2))
        return 0

    if args.cmd == "get-metric":
        data, err = read_json_file(Path(args.path))
        if data is None:
            print(f"ERROR: {err}", file=sys.stderr)
            return 2
        from btc_packet_hub.mcp_server import PacketService
        svc = PacketService(Path(args.path), allow_dir=Path(args.path).resolve().parent)
        print(json.dumps(svc.get_metric(args.key), indent=2))
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
