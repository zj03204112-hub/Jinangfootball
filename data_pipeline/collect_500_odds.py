#!/usr/bin/env python3
"""Collect the European and Asian prices that 500.com publishes per jingcai fixture.

The daily archive file carries one <match> node per fixture with far more priced markets than
the pools we have been using:

  <europe>  1X2 from average, William Hill, Macau, Ladbrokes, Bet365 and Crown
  <asian>   Asian handicap line and water, e.g. "0.840,受半球,0.940" (home +0.5, 0.84 / 0.94)
  <dxq>     over/under line and water, e.g. "0.77,2.5,1.02"
  <rq>      European prices on the handicap
  <kl>      Kelly indices

The Asian water is the piece the repository has been missing: the sharpest market, available
historically for every jingcai fixture, which makes it possible to test whether the Asian line
beats the jingcai line rather than assuming it.

Usage:
    python data_pipeline/collect_500_odds.py --start 2026-10-01 --end 2026-11-04
"""

from __future__ import annotations

import argparse
import gzip
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, timedelta

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(REPO_ROOT, "football_model_database.sqlite")
URL = "https://www.500.com/static/public/jczq/xml/hisdata/{year}/{mmdd}/odds.xml"
HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://trade.500.com/",
           "Accept": "*/*", "Accept-Encoding": "gzip"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS odds_500 (
  match_id      TEXT NOT NULL,
  process_date  TEXT NOT NULL,
  europe_avg    TEXT, europe_bet365 TEXT, europe_wl TEXT, europe_am TEXT,
  europe_lb     TEXT, europe_hg TEXT,
  asian_am      TEXT, asian_bet365 TEXT, asian_hg TEXT, asian_lb TEXT,
  total_am      TEXT, total_bet365 TEXT,
  rq_avg        TEXT, kl_avg TEXT,
  fetched_at    TEXT,
  PRIMARY KEY (match_id, process_date)
);
CREATE INDEX IF NOT EXISTS idx_odds500_date ON odds_500(process_date);
"""


def log(message: str) -> None:
    print(message, flush=True)


def fetch(day: date) -> bytes | None:
    url = URL.format(year=day.strftime("%Y"), mmdd=day.strftime("%m%d"))
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(urllib.request.Request(url, headers=HEADERS), timeout=25) as response:
            raw = response.read()
            if response.headers.get("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)
            return raw if raw.lstrip().startswith(b"<?xml") else None
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError):
        return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", required=True)
    parser.add_argument("--end", required=True)
    parser.add_argument("--delay", type=float, default=1.5)
    args = parser.parse_args()

    connection = sqlite3.connect(DB)
    connection.executescript(SCHEMA)

    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end)
    day = start
    matches = 0
    days_done = 0
    while day <= end:
        raw = fetch(day)
        if raw:
            try:
                root = ET.fromstring(raw)
            except ET.ParseError:
                root = None
            if root is not None:
                rows = []
                for node in root.iter("match"):
                    def attrib(tag: str, source: str) -> str | None:
                        child = node.find(tag)
                        return child.get(source) if child is not None else None
                    rows.append((
                        node.get("id"), node.get("processdate") or day.isoformat(),
                        attrib("europe", "avg"), attrib("europe", "bet365"),
                        attrib("europe", "wl"), attrib("europe", "am"),
                        attrib("europe", "lb"), attrib("europe", "hg"),
                        attrib("asian", "am"), attrib("asian", "bet365"),
                        attrib("asian", "hg"), attrib("asian", "lb"),
                        attrib("dxq", "am"), attrib("dxq", "bet365"),
                        attrib("rq", "avg"), attrib("kl", "avg"),
                        time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())))
                connection.executemany("""
                    INSERT OR REPLACE INTO odds_500
                    (match_id, process_date, europe_avg, europe_bet365, europe_wl, europe_am,
                     europe_lb, europe_hg, asian_am, asian_bet365, asian_hg, asian_lb,
                     total_am, total_bet365, rq_avg, kl_avg, fetched_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", rows)
                matches += len(rows)
                days_done += 1
        day += timedelta(days=1)
        time.sleep(args.delay)

    connection.commit()
    total = connection.execute("SELECT COUNT(*) FROM odds_500").fetchone()[0]
    log(f"days scanned: {days_done}, matches stored: {matches}")
    log(f"odds_500 now holds {total} rows")
    return 0


if __name__ == "__main__":
    sys.exit(main())
