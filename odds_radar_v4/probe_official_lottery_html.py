#!/usr/bin/env python3
"""Probe official public lottery HTML pages and preserve raw snapshots."""
from __future__ import annotations
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from odds_radar_v4 import sporttery_jc_adapter, beidan_official_scraper

OUT = Path("odds_radar_v4/data/official_site_probe")
OUT.mkdir(parents=True, exist_ok=True)
result = {"sporttery": None, "beidan": None}
try:
    result["sporttery"] = sporttery_jc_adapter.fetch_page_snapshot()
except Exception as exc:
    result["sporttery"] = {"source": "sporttery.cn", "error": repr(exc)}
try:
    result["beidan"] = beidan_official_scraper.collect()
except Exception as exc:
    result["beidan"] = {"source": "bjlot.com.cn", "error": repr(exc)}
(OUT / "official_lottery_html_probe.json").write_text(
    json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
)
summary = {}
for name, data in result.items():
    if not isinstance(data, dict):
        summary[name] = {"error": "no result"}
    else:
        summary[name] = {
            "source": data.get("source"),
            "http_status": data.get("http_status"),
            "final_url": data.get("final_url"),
            "html_bytes": data.get("html_bytes"),
            "parsed_table_rows": data.get("parsed_table_rows"),
            "parsed_fixtures": data.get("parsed_fixtures"),
            "pages_attempted": data.get("pages_attempted"),
            "pages_fetched": data.get("pages_fetched"),
            "candidate_rows": len(data.get("candidates", [])),
            "confirmed_rows": data.get("confirmed_count"),
            "error": data.get("error") or data.get("page_errors"),
        }
print(json.dumps(summary, ensure_ascii=False, indent=2))
