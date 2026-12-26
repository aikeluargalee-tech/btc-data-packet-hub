"""Regression tests for index.html warning banner isolation and Compact JSON integrity."""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INDEX_HTML = ROOT / "index.html"
PACKET_JSON = ROOT / "data" / "master_packet_v1.json"


def _extract_main_script() -> str:
    html = INDEX_HTML.read_text(encoding="utf-8")
    scripts = re.findall(r"<script(?![^>]*src=)[^>]*>(.*?)</script>", html, re.S)
    assert scripts, "No inline script found in index.html"
    return scripts[-1]


def _run_node(js_code: str) -> dict:
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as tf:
        tf.write(js_code)
        path = tf.name
    res = subprocess.run(["node", path], capture_output=True, text=True, check=False)
    Path(path).unlink(missing_ok=True)
    assert res.returncode == 0, f"node failed:\nSTDOUT: {res.stdout}\nSTDERR: {res.stderr}"
    return json.loads(res.stdout.strip())


def test_separate_hosts_exist_in_html() -> None:
    html = INDEX_HTML.read_text(encoding="utf-8")
    assert 'id="error-host"' in html
    assert 'id="collection-health-host"' in html


def test_compact_json_preserves_metadata_and_marks_incomplete() -> None:
    js = _extract_main_script()
    m = re.search(r"(function buildCompactLlmJson\(pkt\) \{.*?\n      \})", js, re.S)
    assert m, "buildCompactLlmJson not found"
    script = (
        m.group(1)
        + f"""
const fs = require("fs");
const pkt = JSON.parse(fs.readFileSync({json.dumps(str(PACKET_JSON))}, "utf8"));
const out = buildCompactLlmJson(pkt);
const c = JSON.parse(out);
const derivs = c.sections.derivs || {{}};
const fundingKeys = Object.keys(derivs).filter(k => k.toLowerCase().includes("funding"));
const missingEpi = [];
for (const [sn, body] of Object.entries(c.sections)) {{
  const map = sn === "news" ? body.metrics : body;
  for (const [mk, mv] of Object.entries(map || {{}})) {{
    if (mv && typeof mv === "object" && !mv.epistemic_class) missingEpi.push(mk);
  }}
}}
const nonOkNotesLost = [];
for (const [sn, body] of Object.entries(pkt.sections)) {{
  const origMap = sn === "news" ? body.metrics : body;
  const compMap = sn === "news" ? c.sections.news.metrics : c.sections[sn];
  for (const [mk, mv] of Object.entries(origMap || {{}})) {{
    if (mv && mv.status && mv.status !== "OK" && Array.isArray(mv.notes) && mv.notes.length) {{
      if (!compMap[mk] || !Array.isArray(compMap[mk].notes) || compMap[mk].notes.length !== mv.notes.length) {{
        nonOkNotesLost.push(mk);
      }}
    }}
  }}
}}
console.log(JSON.stringify({{
  bytes: out.length,
  representation: c.compact_llm_mode.representation,
  complete_canonical_packet: c.compact_llm_mode.complete_canonical_packet,
  omitted_count: c.compact_llm_mode.omitted_count,
  omitted_keys_len: c.compact_llm_mode.omitted_keys.length,
  has_metrics_index: "metrics_index" in c,
  missing_epi_count: missingEpi.length,
  non_ok_notes_lost: nonOkNotesLost,
  funding_keys: fundingKeys.map(k => [k, derivs[k].epistemic_class, Boolean(derivs[k].source), Boolean(derivs[k].scope)]),
}}));
"""
    )
    info = _run_node(script)
    assert info["representation"] == "INCOMPLETE_COMPACT_DERIVATIVE"
    assert info["complete_canonical_packet"] is False
    assert info["has_metrics_index"] is False
    assert info["omitted_count"] == info["omitted_keys_len"] and info["omitted_count"] > 0
    assert info["missing_epi_count"] == 0
    assert info["non_ok_notes_lost"] == []
    assert info["funding_keys"] and all(e[1] and e[2] for e in info["funding_keys"])


def test_banner_isolation_and_refresh_lifecycle_in_js() -> None:
    """Tests: initial stale load, stale refresh, HTTP 503 with previous packet, and recovery."""
    js = _extract_main_script()
    harness = r"""
function makeEl(tag, cls = "", text = "") {
  return {
    tagName: tag.toUpperCase(),
    className: cls,
    textContent: text,
    children: [],
    options: [],
    value: "",
    disabled: false,
    classList: { toggle() {}, add() {}, remove() {} },
    addEventListener() {},
    appendChild(ch) { this.children.push(ch); return ch; },
    replaceChildren(...els) {
      this.children = els;
      this.textContent = els.map(e => e.textContent || "").join(" ");
    },
    setAttribute() {},
    getAttribute() { return ""; },
    focus() {},
    querySelectorAll() { return []; },
  };
}
const nodes = {};
function getNode(id) {
  if (!nodes[id]) nodes[id] = makeEl("div");
  return nodes[id];
}
global.document = {
  hidden: false,
  getElementById: getNode,
  createElement: (t) => makeEl(t),
  createDocumentFragment: () => makeEl("fragment"),
  addEventListener() {},
  querySelectorAll() { return []; },
};
global.setInterval = () => 1;
global.setTimeout = () => 1;
global.clearTimeout = () => {};
global.window = {};
const NOW = Date.parse("2026-12-26T10:00:00Z");
Date.now = () => NOW;

const basePkt = {
  schema_name: "master_packet_v1",
  schema_version: "1.0.0",
  pack_no: 30,
  content_hash: "sha256:" + "a".repeat(64),
  upstream_unchanged: false,
  hub_status: "OK",
  complete: true,
  gaps: [],
  spokes: {},
  sections: { structure: {}, spot_flow: {}, derivs: {}, onchain: {}, flows: {}, macro: {}, network: {}, news: { metrics: {}, recent_items: [], future_scheduled_items: [] } },
  metrics_index: {},
  cross_checks: [],
  flags: [],
};
const stalePkt = { ...basePkt, generated_at_utc: "2026-12-26T06:00:00Z", generated_at_sgt: "2026-12-26T14:00:00+08:00" };
const freshPkt = { ...basePkt, pack_no: 31, generated_at_utc: "2026-12-26T09:30:00Z", generated_at_sgt: "2026-12-26T17:30:00+08:00" };

const queue = [
  { ok: true, status: 200, text: JSON.stringify(stalePkt) },   // 1. Initial stale load
  { ok: true, status: 200, text: JSON.stringify(stalePkt) },   // 2. Refresh still stale
  { ok: false, status: 503, text: "" },                        // 3. HTTP 503 with previous packet
  { ok: true, status: 200, text: JSON.stringify(freshPkt) },   // 4. Recovery with fresh packet
];
let callIdx = 0;
global.fetch = async () => {
  const item = queue[callIdx++];
  return { ok: item.ok, status: item.status, text: async () => item.text };
};
"""
    # Expose refreshPacket for deterministic sequential checks inside the IIFE
    patched = js.replace(
        "refreshPacket();\n    })();",
        "global.__refresh = refreshPacket;\n    })();",
    )
    assert "global.__refresh = refreshPacket;" in patched
    runner = (
        harness
        + patched
        + """
(async () => {
  await global.__refresh(); // 1. initial stale load
  const s1 = { err: getNode("error-host").textContent, health: getNode("collection-health-host").textContent };
  await global.__refresh(); // 2. successful refresh returning stale data
  const s2 = { err: getNode("error-host").textContent, health: getNode("collection-health-host").textContent };
  await global.__refresh(); // 3. HTTP 503 with previous packet
  const s3 = { err: getNode("error-host").textContent, health: getNode("collection-health-host").textContent };
  await global.__refresh(); // 4. recovery with fresh packet
  const s4 = { err: getNode("error-host").textContent, health: getNode("collection-health-host").textContent };
  console.log(JSON.stringify({ s1, s2, s3, s4 }));
})();
"""
    )
    res = _run_node(runner)
    # 1. Initial stale load: health warns, error empty
    assert "COLLECTION DELAYED" in res["s1"]["health"] and res["s1"]["err"] == ""
    # 2. Successful refresh returning stale data: health persists, error empty
    assert "COLLECTION DELAYED" in res["s2"]["health"] and res["s2"]["err"] == ""
    # 3. HTTP 503 with previous stale packet: BOTH banners persist!
    assert "HTTP 503" in res["s3"]["err"] and "COLLECTION DELAYED" in res["s3"]["health"]
    # 4. Recovery with fresh packet: BOTH banners clear!
    assert res["s4"]["err"] == "" and res["s4"]["health"] == ""
