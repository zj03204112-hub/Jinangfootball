#!/usr/bin/env python3
"""Keep the opening-to-current record for every bookmaker on every fixture, every day.

The question the user asked — does a line or water move predict the result — cannot be answered
from five scored fixtures. It needs several hundred, which means collecting the whole day, every
day, whether or not anyone is at the keyboard.

titan007's mobile endpoint makes that cheap: one request per odds type returns every fixture in
every league, and each record already carries the opening price next to the current one. So a
single run captures the state of the whole day, and repeated runs capture how it got there.

Table: titan_movement, one row per fixture and bookmaker, with the first sighting kept as the
opening price and the latest as the closing price.

Usage:
    python data_pipeline/collect_titan_movement.py                    # today
    python data_pipeline/collect_titan_movement.py --date 2026-12-12
    python data_pipeline/collect_titan_movement.py --report
"""

from __future__ import annotations

import argparse
import csv
import os
import sqlite3
import sys
from datetime import date as date_type, datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import titan_odds  # noqa: E402

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(REPO_ROOT, "football_model_database.sqlite")

FIELDS = ["match_id", "company", "company_name", "home", "away", "league", "kickoff",
          "line_open", "home_open", "away_open", "line_now", "home_now", "away_now",
          "odds_1x2_home", "odds_1x2_draw", "odds_1x2_away", "first_seen", "last_seen"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS titan_movement (
  match_id      TEXT NOT NULL,
  company       TEXT NOT NULL,
  company_name  TEXT,
  home          TEXT,
  away          TEXT,
  league        TEXT,
  kickoff       TEXT,
  line_open     REAL,
  home_open     REAL,
  away_open     REAL,
  line_now      REAL,
  home_now      REAL,
  away_now      REAL,
  odds_1x2_home REAL,
  odds_1x2_draw REAL,
  odds_1x2_away REAL,
  first_seen    TEXT,
  last_seen     TEXT,
  PRIMARY KEY (match_id, company)
);
CREATE INDEX IF NOT EXISTS idx_tm_kickoff ON titan_movement(kickoff);
CREATE INDEX IF NOT EXISTS idx_tm_event ON titan_movement(home, away);
"""


def collect(connection: sqlite3.Connection, day: str) -> tuple[int, int]:
    asian = titan_odds.day(day, 1)
    if not asian["matches"]:
        return 0, 0
    one_x_two = titan_odds.day(day, 3)["odds"]
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    added = updated = 0
    for match_id, match in asian["matches"].items():
        league = asian["leagues"].get(match["league_id"], "")
        prices = {record["company"]: record for record in one_x_two.get(match_id, [])}
        for record in asian["odds"].get(match_id, []):
            prices_1x2 = prices.get(record["company"], {})
            existing = connection.execute(
                "SELECT 1 FROM titan_movement WHERE match_id = ? AND company = ?",
                (match_id, record["company"])).fetchone()
            connection.execute(
                """INSERT INTO titan_movement (
                     match_id, company, company_name, home, away, league, kickoff,
                     line_open, home_open, away_open, line_now, home_now, away_now,
                     odds_1x2_home, odds_1x2_draw, odds_1x2_away, first_seen, last_seen)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(match_id, company) DO UPDATE SET
                     line_now=excluded.line_now, home_now=excluded.home_now,
                     away_now=excluded.away_now,
                     odds_1x2_home=COALESCE(excluded.odds_1x2_home, titan_movement.odds_1x2_home),
                     odds_1x2_draw=COALESCE(excluded.odds_1x2_draw, titan_movement.odds_1x2_draw),
                     odds_1x2_away=COALESCE(excluded.odds_1x2_away, titan_movement.odds_1x2_away),
                     last_seen=excluded.last_seen""",
                (match_id, record["company"], record["company_name"],
                 match["home"], match["away"], league, match["kickoff"],
                 titan_odds.number(record["open_line"]),
                 titan_odds.number(record["open_home_water"]),
                 titan_odds.number(record["open_away_water"]),
                 titan_odds.number(record["line"]),
                 titan_odds.number(record["home_water"]),
                 titan_odds.number(record["away_water"]),
                 titan_odds.number(prices_1x2.get("home", "")),
                 titan_odds.number(prices_1x2.get("draw", "")),
                 titan_odds.number(prices_1x2.get("away", "")),
                 stamp, stamp))
            if existing:
                updated += 1
            else:
                added += 1
        connection.commit()
    return added, updated


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", default=date_type.today().isoformat())
    parser.add_argument("--report", action="store_true")
    parser.add_argument("--csv", default="", help="merge into this CSV instead of SQLite")
    args = parser.parse_args()

    if args.csv:
        return run_csv(args.csv, args.date)

    connection = sqlite3.connect(DB)
    connection.executescript(SCHEMA)
    connection.row_factory = sqlite3.Row

    if args.report:
        row = connection.execute(
            """SELECT COUNT(*) rows_, COUNT(DISTINCT match_id) matches,
                      COUNT(DISTINCT company) books FROM titan_movement""").fetchone()
        moved = connection.execute(
            """SELECT COUNT(*) FROM titan_movement
               WHERE line_open IS NOT NULL AND line_now IS NOT NULL AND line_open != line_now"""
        ).fetchone()[0]
        print(f"titan_movement: {row['rows_']} 行 / {row['matches']} 场 / {row['books']} 家公司"
              f" / 盘口变动 {moved} 行")
        for item in connection.execute(
                """SELECT substr(kickoff,1,8) d, COUNT(DISTINCT match_id) n
                   FROM titan_movement GROUP BY d ORDER BY d DESC LIMIT 5"""):
            print(f"  {item['d']}: {item['n']} 场")
        return 0

    added, updated = collect(connection, args.date)
    total = connection.execute("SELECT COUNT(*) FROM titan_movement").fetchone()[0]
    print(f"{args.date}: 新增 {added}，更新 {updated}，表内共 {total} 行")
    return 0


def run_csv(path: str, day: str) -> int:
    """The runner path: the repository holds a CSV, not the database."""
    asian = titan_odds.day(day, 1)
    if not asian["matches"]:
        print(f"{day}: 取不到数据")
        return 1
    one_x_two = titan_odds.day(day, 3)["odds"]
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    rows: dict[tuple[str, str], dict] = {}
    if os.path.exists(path):
        with open(path, newline="", encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                rows[(row.get("match_id", ""), row.get("company", ""))] = {
                    k: row.get(k, "") for k in FIELDS}

    added = updated = 0
    for match_id, match in asian["matches"].items():
        league = asian["leagues"].get(match["league_id"], "")
        prices = {record["company"]: record for record in one_x_two.get(match_id, [])}
        for record in asian["odds"].get(match_id, []):
            key = (match_id, record["company"])
            existing = rows.get(key)
            if existing:
                updated += 1
            else:
                added += 1
                existing = {k: "" for k in FIELDS}
            price = prices.get(record["company"], {})
            existing.update({
                "match_id": match_id, "company": record["company"],
                "company_name": record["company_name"],
                "home": match["home"], "away": match["away"],
                "league": league, "kickoff": match["kickoff"],
                "line_open": record["open_line"], "home_open": record["open_home_water"],
                "away_open": record["open_away_water"],
                "line_now": record["line"], "home_now": record["home_water"],
                "away_now": record["away_water"],
                "odds_1x2_home": price.get("home", "") or existing.get("odds_1x2_home", ""),
                "odds_1x2_draw": price.get("draw", "") or existing.get("odds_1x2_draw", ""),
                "odds_1x2_away": price.get("away", "") or existing.get("odds_1x2_away", ""),
                "first_seen": existing.get("first_seen") or stamp,
                "last_seen": stamp,
            })
            rows[key] = existing

    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        for row in sorted(rows.values(), key=lambda r: (r.get("kickoff", ""), r.get("match_id", ""),
                                                        r.get("company", ""))):
            writer.writerow({k: row.get(k, "") for k in FIELDS})

    moved = sum(1 for r in rows.values()
                if r.get("line_open") not in ("", None) and r.get("line_now") not in ("", None)
                and str(r["line_open"]) != str(r["line_now"]))
    print(f"{day}: 新增 {added}，更新 {updated}，CSV 共 {len(rows)} 行，盘口变动 {moved} 行 → {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
