#!/usr/bin/env python3
"""Capture Bet365's 1X2 prices per fixture and keep every snapshot, so the time nodes can be
reconstructed afterwards.

The nodes asked for are 初盘, T-24h, T-12h, T-6h, T-1h, T-30min and 即时盘. They are not a
property of any one fetch: they are the price closest to a given distance before kick-off, so
the only way to have them is to keep capturing and then look backwards.

500.com publishes one Bet365 triple per fixture inside its per-day odds file, as

    <europe avg="..." bet365="3.70,3.40,1.90" ... />

and the fixture's identity (jingcai match number, kick-off, teams) sits in the sibling match
file. Each run stores whatever it can see, stamped with the capture time; the nodes table is
then rebuilt from those stamps.

Usage:
    python data_pipeline/collect_bet365_odds.py            # capture today and yesterday
    python data_pipeline/collect_bet365_odds.py --nodes    # rebuild the time-node view
"""

from __future__ import annotations

import argparse
import gzip
import os
import sqlite3
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(REPO_ROOT, "football_model_database.sqlite")
URL = "https://www.500.com/static/public/jczq/xml/hisdata/{year}/{mmdd}/{name}.xml"
HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://trade.500.com/",
           "Accept": "*/*", "Accept-Encoding": "gzip"}
NODES = {
    "T-24h": 24.0,
    "T-12h": 12.0,
    "T-6h": 6.0,
    "T-1h": 1.0,
    "T-30min": 0.5,
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS bet365_odds (
  match_date   TEXT NOT NULL,
  match_num    TEXT NOT NULL,
  kickoff      TEXT,
  home         TEXT,
  away         TEXT,
  home_odds    REAL,
  draw_odds    REAL,
  away_odds    REAL,
  captured_at  TEXT NOT NULL,
  PRIMARY KEY (match_num, captured_at)
);
CREATE INDEX IF NOT EXISTS idx_bet365_num ON bet365_odds(match_num);

CREATE TABLE IF NOT EXISTS bet365_nodes (
  match_date   TEXT NOT NULL,
  match_num    TEXT NOT NULL,
  home         TEXT,
  away         TEXT,
  kickoff      TEXT,
  opening_home REAL, opening_draw REAL, opening_away REAL,
  t24_home     REAL, t24_draw REAL, t24_away REAL,
  t12_home     REAL, t12_draw REAL, t12_away REAL,
  t6_home      REAL, t6_draw REAL, t6_away REAL,
  t1_home      REAL, t1_draw REAL, t1_away REAL,
  t30_home     REAL, t30_draw REAL, t30_away REAL,
  live_home    REAL, live_draw REAL, live_away REAL,
  snapshots    INTEGER,
  rebuilt_at   TEXT,
  PRIMARY KEY (match_date, match_num)
);
"""


def log(message: str) -> None:
    print(message, flush=True)


def fetch(day: date, name: str) -> bytes | None:
    url = URL.format(year=day.strftime("%Y"), mmdd=day.strftime("%m%d"), name=name)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(urllib.request.Request(url, headers=HEADERS), timeout=25) as response:
            raw = response.read()
            if response.headers.get("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)
            return raw
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError):
        return None


def capture(connection, day: date, stamp: str) -> int:
    raw = fetch(day, "match")
    if not raw:
        return 0
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return 0
    fixtures = {}
    for node in root.iter("match"):
        attributes = dict(node.attrib)
        number = attributes.get("matchnum")
        if number:
            fixtures[attributes.get("id") or ""] = attributes
    if not fixtures:
        return 0

    raw = fetch(day, "odds")
    if not raw:
        return 0
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return 0
    written = 0
    for node in root.iter("match"):
        fixture = fixtures.get(node.get("id") or "")
        if not fixture:
            continue
        europe = node.find("europe")
        if europe is None:
            continue
        triple = europe.get("bet365")
        if not triple:
            continue
        parts = triple.split(",")
        if len(parts) != 3:
            continue
        try:
            home, draw, away = (float(x) for x in parts)
        except ValueError:
            continue
        if min(home, draw, away) <= 1.0:
            continue
        kickoff = f"{fixture.get('matchdate') or ''} {fixture.get('matchtime') or ''}".strip()
        connection.execute("""
            INSERT INTO bet365_odds (match_date, match_num, kickoff, home, away,
                                     home_odds, draw_odds, away_odds, captured_at)
            VALUES (?,?,?,?,?,?,?,?,?)
            ON CONFLICT(match_num, captured_at) DO UPDATE SET
              home_odds=excluded.home_odds, draw_odds=excluded.draw_odds,
              away_odds=excluded.away_odds""", (
            fixture.get("matchdate") or day.isoformat(), fixture.get("matchnum"),
            kickoff, fixture.get("homename"), fixture.get("awayname"),
            home, draw, away, stamp))
        written += 1
    connection.commit()
    return written


def rebuild_nodes(connection) -> int:
    """For each fixture, pick the snapshot nearest each time node before kick-off."""
    rows = connection.execute("""
        SELECT match_num, match_date, home, away, kickoff, home_odds, draw_odds, away_odds,
               captured_at
        FROM bet365_odds ORDER BY match_num, captured_at""").fetchall()
    grouped: dict[str, list[tuple]] = {}
    for row in rows:
        grouped.setdefault(row[0], []).append(row)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    written = 0
    for number, series in grouped.items():
        first = series[0]
        last = series[-1]
        kickoff = first[4]
        try:
            kickoff_dt = datetime.fromisoformat(kickoff.replace(" ", "T") + "+08:00")
        except ValueError:
            kickoff_dt = None
        picked: dict[str, tuple | None] = {name: None for name in NODES}
        if kickoff_dt:
            for row in series:
                try:
                    when = datetime.fromisoformat(row[8].replace("Z", "+00:00"))
                except ValueError:
                    continue
                hours_before = (kickoff_dt - when).total_seconds() / 3600
                if hours_before < 0:
                    continue
                for name, target in NODES.items():
                    if hours_before >= target:
                        if picked[name] is None or hours_before < picked[name][0]:
                            picked[name] = (hours_before, row)
        values = [first[1], number, first[2], first[3], kickoff,
                  first[5], first[6], first[7]]
        for name in ("T-24h", "T-12h", "T-6h", "T-1h", "T-30min"):
            hit = picked[name]
            if hit:
                values.extend([hit[1][5], hit[1][6], hit[1][7]])
            else:
                values.extend([None, None, None])
        values.extend([last[5], last[6], last[7], len(series), stamp])
        connection.execute("""
            INSERT INTO bet365_nodes (
              match_date, match_num, home, away, kickoff,
              opening_home, opening_draw, opening_away,
              t24_home, t24_draw, t24_away, t12_home, t12_draw, t12_away,
              t6_home, t6_draw, t6_away, t1_home, t1_draw, t1_away,
              t30_home, t30_draw, t30_away, live_home, live_draw, live_away,
              snapshots, rebuilt_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(match_date, match_num) DO UPDATE SET
              opening_home=excluded.opening_home, opening_draw=excluded.opening_draw,
              opening_away=excluded.opening_away,
              t24_home=excluded.t24_home, t24_draw=excluded.t24_draw, t24_away=excluded.t24_away,
              t12_home=excluded.t12_home, t12_draw=excluded.t12_draw, t12_away=excluded.t12_away,
              t6_home=excluded.t6_home, t6_draw=excluded.t6_draw, t6_away=excluded.t6_away,
              t1_home=excluded.t1_home, t1_draw=excluded.t1_draw, t1_away=excluded.t1_away,
              t30_home=excluded.t30_home, t30_draw=excluded.t30_draw, t30_away=excluded.t30_away,
              live_home=excluded.live_home, live_draw=excluded.live_draw,
              live_away=excluded.live_away, snapshots=excluded.snapshots,
              rebuilt_at=excluded.rebuilt_at""", values)
        written += 1
    connection.commit()
    return written


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--nodes", action="store_true",
                        help="only rebuild the time-node view from stored snapshots")
    parser.add_argument("--days", type=int, default=2,
                        help="how many past days to scan for new snapshots")
    args = parser.parse_args()

    connection = sqlite3.connect(DB, timeout=30)
    connection.executescript(SCHEMA)

    if not args.nodes:
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        today = date.today()
        total = 0
        for offset in range(args.days):
            day = today - timedelta(days=offset)
            got = capture(connection, day, stamp)
            if got:
                log(f"  {day}: {got} 场")
            total += got
        log(f"captured {total} rows at {stamp}")

    written = rebuild_nodes(connection)
    log(f"nodes rebuilt: {written} 场")
    for row in connection.execute("""
            SELECT match_num, home, away, kickoff, opening_home, opening_draw, opening_away,
                   live_home, live_draw, live_away, snapshots
            FROM bet365_nodes ORDER BY match_date DESC, match_num LIMIT 8"""):
        log(f"  {row[0]} {row[1]}-{row[2]}  {row[3]}  初盘 {row[4]}/{row[5]}/{row[6]}  "
            f"即时 {row[7]}/{row[8]}/{row[9]}  ({row[10]} 个快照)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
