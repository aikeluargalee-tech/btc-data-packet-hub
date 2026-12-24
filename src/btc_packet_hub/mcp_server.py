"""Phase 2: Thin read-only stdio MCP server for M1: BTC Master Data Packet Hub.

Design rules:
- Pure read-only (no writes, no scraping, no subprocesses).
- Logging goes strictly to sys.stderr — never write non-protocol bytes to stdout.
- Path traversal guard enforces packet path resides inside allowed root directory.
- Core logic lives in PacketService so unit tests run in-memory without requiring the mcp package.
"""

from __future__ import annotations

import argparse
import difflib
import json
import logging
import sys
from pathlib import Path
from typing import Any

from btc_packet_hub.fetcher import read_json_file

from btc_packet_hub.freshness import current

logger = logging.getLogger("btc_packet_hub.mcp")


class PacketService:
    """Stateless read-only query facade over master_packet_v1.json."""

    def __init__(self, packet_path: Path, *, allow_dir: Path | None = None) -> None:
        resolved = packet_path.expanduser().resolve()
        root = (allow_dir or resolved.parent).expanduser().resolve()
        if not resolved.is_relative_to(root):
            raise ValueError(f"Access denied: {resolved} is outside allowed directory {root}")
        self.packet_path = resolved
        self.allow_dir = root

    def _load(self) -> tuple[dict[str, Any] | None, str | None]:
        from .keyhole import KEY
        packet, error = read_json_file(self.packet_path)
        if packet and KEY in packet.get("sections", {}).get("derivs", {}):
            env = packet["sections"]["derivs"][KEY]
            status = current(packet)["metrics"][KEY]["status"]
            if status != "OK":
                env.pop("reference_usd", None)
                env.update(value=None, build_status=env["status"], status=status,
                           reason=env.get("reason") or "read_time_" + status.lower())
        return packet, error

    def _iter_metrics(self, packet: dict[str, Any]) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for sec_name, body in (packet.get("sections") or {}).items():
            m_map = body.get("metrics") if (sec_name == "news" and isinstance(body, dict)) else body
            if isinstance(m_map, dict):
                out.update(m_map)
        return out

    def get_snapshot(self, section: str | None = None) -> dict[str, Any]:
        packet, err = self._load()
        if packet is None:
            return {"error": "packet_unavailable", "detail": err}
        sections = packet.get("sections") or {}
        if section is not None:
            sec_key = section.strip()
            if sec_key not in sections:
                return {
                    "error": "unknown_section",
                    "requested": sec_key,
                    "valid_sections": sorted(sections.keys()),
                }
            return {
                "schema_name": packet.get("schema_name"),
                "schema_version": packet.get("schema_version"),
                "pack_no": packet.get("pack_no"),
                "content_hash": packet.get("content_hash"),
                "upstream_unchanged": packet.get("upstream_unchanged"),
                "last_data_change_utc": packet.get("last_data_change_utc"),
                "last_data_change_sgt": packet.get("last_data_change_sgt"),
                "generated_at_utc": packet.get("generated_at_utc"),
                "generated_at_sgt": packet.get("generated_at_sgt"),
                "generated_display": packet.get("generated_display"),
                "hub_status": packet.get("hub_status"),
                "complete": packet.get("complete"),
                "gaps": packet.get("gaps"),
                "spokes": packet.get("spokes"),
                "cross_checks": packet.get("cross_checks"),
                "current": current(packet),
                "section": sec_key,
                "data": sections[sec_key],
            }
        return {**packet, "current": current(packet)}

    def get_metric(self, key: str) -> dict[str, Any]:
        packet, err = self._load()
        if packet is None:
            return {"error": "packet_unavailable", "detail": err}
        k = key.strip()
        all_metrics = self._iter_metrics(packet)
        if k not in all_metrics:
            suggestions = difflib.get_close_matches(k, sorted(all_metrics.keys()), n=5, cutoff=0.45)
            return {"error": "metric_not_found", "key": k, "suggestions": suggestions}
        env = all_metrics[k]
        spoke_id = str(env.get("source", "")).split(":", 1)[0]
        spoke = (packet.get("spokes") or {}).get(spoke_id)
        related_xc = [
            xc for xc in (packet.get("cross_checks") or [])
            if xc.get("left_key") == k or xc.get("right_key") == k
        ]
        return {
            "key": k,
            "pack_no": packet.get("pack_no"),
            "metric": env,
            "current": current(packet)["metrics"][k],
            "generated_at_utc": packet.get("generated_at_utc"),
            "generated_at_sgt": packet.get("generated_at_sgt"),
            "spoke": {
                "id": spoke_id,
                "status": spoke.get("status") if isinstance(spoke, dict) else None,
                "age_h": spoke.get("age_h") if isinstance(spoke, dict) else None,
            },
            "cross_checks_basis": "at_build_only",
            "cross_checks": related_xc,
        }

    def get_health(self) -> dict[str, Any]:
        packet, err = self._load()
        if packet is None:
            return {"error": "packet_unavailable", "detail": err}
        xcs = packet.get("cross_checks") or []
        xc_summary = {"ok": 0, "conflict": 0, "skipped_gap": 0, "missing": 0}
        for xc in xcs:
            st = str(xc.get("status", "")).lower()
            if st in xc_summary:
                xc_summary[st] += 1
        return {
            "schema_name": packet.get("schema_name"),
            "schema_version": packet.get("schema_version"),
            "pack_no": packet.get("pack_no"),
            "content_hash": packet.get("content_hash"),
            "upstream_unchanged": packet.get("upstream_unchanged"),
            "last_data_change_utc": packet.get("last_data_change_utc"),
            "last_data_change_sgt": packet.get("last_data_change_sgt"),
            "generated_at_utc": packet.get("generated_at_utc"),
            "generated_at_sgt": packet.get("generated_at_sgt"),
            "generated_display": packet.get("generated_display"),
            "hub_status": packet.get("hub_status"),
            "complete": packet.get("complete"),
            "gaps": packet.get("gaps"),
            "spokes": packet.get("spokes"),
            "current": current(packet),
            "cross_checks_summary": xc_summary,
            "cross_checks": xcs,
        }

    def list_metrics(
        self,
        section: str | None = None,
        prefix: str | None = None,
        status: str | None = None,
    ) -> dict[str, Any]:
        packet, err = self._load()
        if packet is None:
            return {"error": "packet_unavailable", "detail": err}
        sections = packet.get("sections") or {}
        if section is not None:
            sec_key = section.strip()
            if sec_key not in sections:
                return {"error": "unknown_section", "valid_sections": sorted(sections.keys())}
            body = sections[sec_key]
            m_map = body.get("metrics") if (sec_key == "news" and isinstance(body, dict)) else body
        else:
            m_map = self._iter_metrics(packet)

        clocks = current(packet)["metrics"]
        want_status = status.strip().upper() if status else None
        want_prefix = prefix.strip() if prefix else None
        items: list[dict[str, Any]] = []
        for k, env in sorted(m_map.items()):
            if want_prefix and not k.startswith(want_prefix):
                continue
            if want_status and clocks[k]["status"] != want_status:
                continue
            items.append(
                {
                    "key": k,
                    "current": clocks[k],
                    "status": clocks[k]["status"],
                    "build_status": env.get("build_status", env.get("status")),
                    "unit": env.get("unit"),
                    "epistemic_class": env.get("epistemic_class"),
                    "source": env.get("source"),
                    "as_of_utc": env.get("as_of_utc"),
                }
            )
        return {"count": len(items), "metrics": items}


def build_mcp_server(service: PacketService) -> Any:
    """Create and configure a read-only FastMCP/MCPServer instance.

    Requires the optional `mcp` package (`pip install -e ".[mcp]"`).
    """
    try:
        from mcp.server.fastmcp import FastMCP
        from mcp.types import ToolAnnotations
    except ImportError as exc:
        raise RuntimeError(
            "Optional dependency 'mcp' is not installed. Run: pip install -e '.[mcp]'"
        ) from exc

    mcp = FastMCP("m1-btc-master-packet-hub")
    ro_annotations = ToolAnnotations(
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    )

    @mcp.tool(annotations=ro_annotations, structured_output=True)
    def get_snapshot(section: str | None = None) -> dict[str, Any]:
        """Read master_packet_v1 metadata and all sections, or one named section (read-only)."""
        logger.info("get_snapshot section=%s", section)
        return service.get_snapshot(section=section)

    @mcp.tool(annotations=ro_annotations, structured_output=True)
    def get_metric(key: str) -> dict[str, Any]:
        """Fetch one normalized metric envelope by exact canonical key, plus spoke health and cross-checks."""
        logger.info("get_metric key=%s", key)
        return service.get_metric(key=key)

    @mcp.tool(annotations=ro_annotations, structured_output=True)
    def get_health() -> dict[str, Any]:
        """Return hub_status, completeness, gaps, per-spoke health, and cross-check summary."""
        logger.info("get_health")
        return service.get_health()

    @mcp.tool(annotations=ro_annotations, structured_output=True)
    def list_metrics(
        section: str | None = None,
        prefix: str | None = None,
        status: str | None = None,
    ) -> dict[str, Any]:
        """List available canonical metric keys with optional section, prefix, or current status filters. build_status preserves the snapshot."""
        logger.info("list_metrics section=%s prefix=%s status=%s", section, prefix, status)
        return service.list_metrics(section=section, prefix=prefix, status=status)

    @mcp.resource("packet://master/v1")
    def read_master_packet() -> str:
        """Full master_packet_v1 JSON document (read-only)."""
        return json.dumps(service._load()[0], indent=2, ensure_ascii=False)

    @mcp.resource("packet://master/v1/health")
    def read_health_resource() -> str:
        """Compact master_packet_v1 health JSON document (read-only)."""
        return json.dumps(service.get_health(), indent=2, ensure_ascii=False)

    return mcp


def main(argv: list[str] | None = None) -> int:
    # Crucial for stdio MCP transport: log exclusively to stderr.
    logging.basicConfig(
        stream=sys.stderr,
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    parser = argparse.ArgumentParser(description="M1 read-only stdio MCP server for master_packet_v1.")
    parser.add_argument(
        "--packet",
        default=str(Path(__file__).resolve().parents[2] / "data" / "master_packet_v1.json"),
        help="Path to master_packet_v1.json",
    )
    parser.add_argument(
        "--allow-dir",
        default=None,
        help="Allowlisted parent directory containing the packet JSON (defaults to packet parent dir)",
    )
    args = parser.parse_args(argv)
    service = PacketService(
        Path(args.packet),
        allow_dir=Path(args.allow_dir) if args.allow_dir else None,
    )
    server = build_mcp_server(service)
    server.run(transport="stdio")
    return 0


if __name__ == "__main__":
    sys.exit(main())
