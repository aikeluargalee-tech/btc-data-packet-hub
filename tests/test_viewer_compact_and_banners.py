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
WORKER_JS = ROOT / "scheduler" / "cloudflare-worker" / "worker.js"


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


def test_worker_js_syntax_valid() -> None:
    res = subprocess.run(["node", "--check", str(WORKER_JS)], capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stderr


def test_compact_json_after_current_view_utf8_and_legend_roundtrip() -> None:
    """Runs the exact clipboard pipeline buildCompactLlmJson(currentView(pkt)) and verifies UTF-8 size & lossless legend."""
    js = _extract_main_script()
    patched = js.replace(
        "refreshPacket();\n    })();",
        "global.__buildCompact = buildCompactLlmJson; global.__currentView = currentView;\n    })();",
    )
    assert "global.__buildCompact = buildCompactLlmJson;" in patched
    harness = r"""
function makeEl(tag, cls = "", text = "") {
  return {
    tagName: tag.toUpperCase(), className: cls, textContent: text,
    children: [], options: [], value: "", disabled: false,
    classList: { toggle() {}, add() {}, remove() {} },
    addEventListener() {}, appendChild(ch) { this.children.push(ch); return ch; },
    replaceChildren(...els) { this.children = els; this.textContent = els.map(e => e.textContent || "").join(" "); },
    setAttribute() {}, getAttribute() { return ""; }, focus() {}, querySelectorAll() { return []; },
  };
}
const nodes = {};
const getNode = (id) => (nodes[id] ||= makeEl("div"));
global.document = {
  hidden: false, getElementById: getNode,
  createElement: (t) => makeEl(t), createDocumentFragment: () => makeEl("fragment"),
  addEventListener() {}, querySelectorAll() { return []; },
};
global.setInterval = () => 1;
global.setTimeout = () => 1;
global.clearTimeout = () => {};
global.window = {};
"""
    runner = (
        harness
        + patched
        + f"""
const fs = require("fs");
const rawPkt = JSON.parse(fs.readFileSync({json.dumps(str(PACKET_JSON))}, "utf8"));
const builtMs = Date.parse(rawPkt.generated_at_utc);
const results = {{}};
for (const [label, offsetH] of [["fresh", 0.1], ["stale_6h", 6.0]]) {{
  Date.now = () => builtMs + offsetH * 3600000;
  const view = global.__currentView(rawPkt);
  const out = global.__buildCompact(view);
  const utf8Bytes = new TextEncoder().encode(out).length;
  const c = JSON.parse(out);
  const L = c.meta_legend;
  let roundtripMismatches = 0;
  let omittedMissingMeta = 0;
  let nonOkNotesLost = 0;
  for (const [sn, body] of Object.entries(view.sections)) {{
    const origMap = sn === "news" ? body.metrics : body;
    const compMap = sn === "news" ? c.sections.news.metrics : c.sections[sn];
    for (const [mk, orig] of Object.entries(origMap || {{}})) {{
      const comp = compMap[mk];
      if (!comp || typeof comp !== "object") continue;
      for (const f of ["source", "scope", "cadence", "epistemic_class", "unit", "as_of_utc", "as_of_sgt"]) {{
        if (typeof orig[f] === "string" && orig[f]) {{
          const raw = comp[f];
          const resolved = (typeof raw === "string" && raw.startsWith("~") && L[f]) ? L[f][raw] : raw;
          if (resolved !== orig[f]) roundtripMismatches++;
        }}
      }}
      if (comp.omitted) {{
        if (!comp.as_of_utc || !comp.as_of_sgt || !comp.scope || !comp.cadence || !comp.epistemic_class || !comp.source) {{
          omittedMissingMeta++;
        }}
      }}
      if (orig.status && orig.status !== "OK" && Array.isArray(orig.notes) && orig.notes.length) {{
        if (!Array.isArray(comp.notes) || comp.notes.length !== orig.notes.length) nonOkNotesLost++;
      }}
    }}
  }}
  results[label] = {{
    utf8Bytes,
    kib: +(utf8Bytes / 1024).toFixed(1),
    representation: c.compact_llm_mode.representation,
    complete_canonical_packet: c.compact_llm_mode.complete_canonical_packet,
    omitted_count: c.compact_llm_mode.omitted_count,
    roundtripMismatches,
    omittedMissingMeta,
    nonOkNotesLost,
    hub_status: c.hub_status,
  }};
}}
console.log(JSON.stringify(results));
"""
    )
    res = _run_node(runner)
    for label in ("fresh", "stale_6h"):
        r = res[label]
        assert r["representation"] == "INCOMPLETE_COMPACT_DERIVATIVE"
        assert r["complete_canonical_packet"] is False
        assert r["roundtripMismatches"] == 0
        assert r["omittedMissingMeta"] == 0
        assert r["nonOkNotesLost"] == 0
        limit = 180000 if label == "fresh" else 205000
        assert r["utf8Bytes"] < limit, f"{label} compact UTF-8 size {r['utf8Bytes']} B >= {limit} B"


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
  { ok: true, status: 200, text: JSON.stringify(stalePkt) },
  { ok: true, status: 200, text: JSON.stringify(stalePkt) },
  { ok: false, status: 503, text: "" },
  { ok: true, status: 200, text: JSON.stringify(freshPkt) },
];
let callIdx = 0;
global.fetch = async () => {
  const item = queue[callIdx++];
  return { ok: item.ok, status: item.status, text: async () => item.text };
};
"""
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
  await global.__refresh();
  const s1 = { err: getNode("error-host").textContent, health: getNode("collection-health-host").textContent };
  await global.__refresh();
  const s2 = { err: getNode("error-host").textContent, health: getNode("collection-health-host").textContent };
  await global.__refresh();
  const s3 = { err: getNode("error-host").textContent, health: getNode("collection-health-host").textContent };
  await global.__refresh();
  const s4 = { err: getNode("error-host").textContent, health: getNode("collection-health-host").textContent };
  console.log(JSON.stringify({ s1, s2, s3, s4 }));
})();
"""
    )
    res = _run_node(runner)
    assert "COLLECTION DELAYED" in res["s1"]["health"] and res["s1"]["err"] == ""
    assert "COLLECTION DELAYED" in res["s2"]["health"] and res["s2"]["err"] == ""
    assert "HTTP 503" in res["s3"]["err"] and "COLLECTION DELAYED" in res["s3"]["health"]
    assert res["s4"]["err"] == "" and res["s4"]["health"] == ""
