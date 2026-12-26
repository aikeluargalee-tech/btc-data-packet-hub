"""Keep the standalone Pages viewer in sync with the Python expiry contract."""
import json
from pathlib import Path
import re

from btc_packet_hub.normalize import load_contract


def test_viewer_cadences_match_contract():
    html = (Path(__file__).resolve().parents[1] / "index.html").read_text(encoding="utf-8")
    limits = re.search(r"const limits = (\{.*?\});", html, re.DOTALL)
    assert limits, "Expected the standalone viewer's JSON expiry table"
    assert json.loads(limits.group(1)) == load_contract()["metric_max_age_h"]
