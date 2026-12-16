#!/usr/bin/env python3
"""Quota-conscious, read-only Tipsme odds probe for Odds Radar V4.

Usage:
  TIPSME_API_KEY=... python tipsme_probe.py --match-id 115318
  TIPSME_API_KEY=... python tipsme_probe.py --match-id 115318 --hkjc

Each invocation makes exactly one API request. It never polls in a loop.
Raw responses are appended to JSONL so provider fields are not silently lost.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

BASE = "https://api.tipsme.hk/v1/football/matches"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--match-id", required=True, type=int)
    parser.add_argument("--hkjc", action="store_true",
                        help="Request HKJC board including correct-score markets")
    parser.add_argument("--output", default="data/tipsme_raw.jsonl")
    parser.add_argument("--match-meta", default=None,
                        help="Optional JSON file containing verified fixture metadata from the fixture-list response")
    args = parser.parse_args()

    key = os.environ.get("TIPSME_API_KEY")
    if not key:
        print("Missing TIPSME_API_KEY environment variable; no request made.", file=sys.stderr)
        return 2

    if args.hkjc:
        url = f"{BASE}/{args.match_id}/odds/hkjc?markets=matchResult,handicap,overUnder,correctScore,firstHalfMatchResult,firstHalfOverUnder,firstHalfHandicap,firstHalfCorrectScore"
    else:
        url = f"{BASE}/{args.match_id}/odds"

    request = urllib.request.Request(
        url,
        headers={"Authorization": f"Bearer {key}", "Accept": "application/json",
                 "Accept-Language": "zh-CN", "User-Agent": "OddsRadarV4/0.1"},
        method="GET",
    )
    fetched_at = dt.datetime.now(dt.timezone.utc).isoformat()
    try:
        with urllib.request.urlopen(request, timeout=25) as response:
            status = response.status
            body = response.read().decode("utf-8")
            headers = {k: v for k, v in response.headers.items()
                       if k.lower().startswith(("x-quota-", "x-ratelimit-", "retry-after"))}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        print(f"HTTP {exc.code}: {body[:1000]}", file=sys.stderr)
        if exc.code == 429:
            print("Quota/rate limited. Respect Retry-After; do not retry-loop.", file=sys.stderr)
        return 1
    except (urllib.error.URLError, TimeoutError) as exc:
        print(f"Network error: {exc}", file=sys.stderr)
        return 1

    match_meta = None
    if args.match_meta and Path(args.match_meta).is_file():
        try:
            match_meta = json.loads(Path(args.match_meta).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"Could not read match metadata: {exc}", file=sys.stderr)
            return 2

    record = {
        "source": "tipsme",
        "endpoint_type": "hkjc_markets" if args.hkjc else "bookmaker_odds",
        "match_id": args.match_id,
        "match_meta": match_meta,
        "fetched_at_utc": fetched_at,
        "http_status": status,
        "quota_headers": headers,
        "raw": json.loads(body),
    }
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
    print(json.dumps({
        "saved_to": str(output),
        "match_id": args.match_id,
        "endpoint_type": record["endpoint_type"],
        "quota_headers": headers,
        "note": "One request completed; raw response preserved without bookmaker or market substitution."
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
