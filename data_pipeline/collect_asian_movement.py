#!/usr/bin/env python3
"""Record the Asian line's travel from opening to closing, while it is still visible.

500.com keeps a per-bookmaker change history for a fixture, and drops it once the match kicks off.
That makes the movement a perishable asset: it has to be captured before the match, and the only way
to build a backtestable record is to collect every day and keep it.

Each run walks the fixtures the odds site is currently serving, pulls the full history for every
bookmaker it publishes, and stores the first and last record plus the number of changes. Re-running
updates the closing value, so a fixture collected at noon and again at midnight ends up with its真
closing line.

Table: asian_movement, one row per fixture and bookmaker.

Two destinations. With --csv it merges into a committed CSV, which is how the GitHub Actions run
works — that runner has no local database. Without it the rows go into the SQLite table, which is
what the local analysis reads. Both are keyed on (fid, company), so repeated runs update the closing
value rather than piling up duplicates.

Usage:
    python data_pipeline/collect_asian_movement.py                  # 本地 SQLite
    python data_pipeline/collect_asian_movement.py --csv PATH       # 仓库 CSV（Actions 用）
    python data_pipeline/collect_asian_movement.py --report
"""

from __future__ import annotations

import argparse
import csv
import os
import sqlite3
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import wu500_asia as source  # noqa: E402

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(REPO_ROOT, "football_model_database.sqlite")
CSV_FIELDS = ["fid", "company", "title", "home", "away", "league",
              "opening_home_water", "opening_line", "opening_line_num", "opening_away_water",
              "opening_time", "closing_home_water", "closing_line", "closing_line_num",
              "closing_away_water", "closing_time", "moves", "first_seen", "last_seen"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS asian_movement (
  fid           TEXT NOT NULL,
  company       INTEGER NOT NULL,
  title         TEXT,
  home          TEXT,
  away          TEXT,
  league        TEXT,
  opening_home_water TEXT,
  opening_line  TEXT,
  opening_line_num REAL,
  opening_away_water TEXT,
  opening_time  TEXT,
  closing_home_water TEXT,
  closing_line  TEXT,
  closing_line_num REAL,
  closing_away_water TEXT,
  closing_time  TEXT,
  moves         INTEGER,
  first_seen    TEXT,
  last_seen     TEXT,
  PRIMARY KEY (fid, company)
);
CREATE INDEX IF NOT EXISTS idx_am_home ON asian_movement(home, away);
"""


def split_title(title: str) -> tuple[str, str, str]:
    core = title.split("(")[0]
    league = ""
    if "(" in title:
        league = title.split("(", 1)[1].rstrip("）)")
    separator = "VS" if "VS" in core else ("-" if "-" in core else None)
    if not separator:
        return core, "", league
    home, away = core.split(separator, 1)
    return home, away, league


def load_csv(path: str) -> dict[tuple[str, str], dict]:
    rows = {}
    if not os.path.exists(path):
        return rows
    with open(path, newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            rows[(row.get("fid"), str(row.get("company")))] = {k: row.get(k, "") for k in CSV_FIELDS}
    return rows


def save_csv(path: str, rows: dict[tuple[str, str], dict]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    ordered = sorted(rows.values(), key=lambda r: (r.get("fid", ""), int(r.get("company") or 0)))
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
        writer.writeheader()
        for row in ordered:
            writer.writerow({k: row.get(k, "") for k in CSV_FIELDS})


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", action="store_true")
    parser.add_argument("--limit", type=int, default=0, help="only the first N fixtures")
    parser.add_argument("--csv", default="", help="merge into this CSV instead of SQLite")
    parser.add_argument("--budget", type=float, default=420.0,
                        help="stop after this many seconds (the runner kills a job at 20 min)")
    args = parser.parse_args()

    if args.csv:
        return run_csv(args.csv, args.budget)
    connection = sqlite3.connect(DB)
    connection.executescript(SCHEMA)
    connection.row_factory = sqlite3.Row

    if args.report:
        total = connection.execute("SELECT COUNT(*) FROM asian_movement").fetchone()[0]
        fixtures = connection.execute(
            "SELECT COUNT(DISTINCT fid) FROM asian_movement").fetchone()[0]
        moved = connection.execute(
            """SELECT COUNT(*) FROM asian_movement
               WHERE opening_line_num IS NOT NULL AND closing_line_num IS NOT NULL
                 AND opening_line_num != closing_line_num""").fetchone()[0]
        print(f"asian_movement: {total} 行 / {fixtures} 场 / 盘口变动 {moved} 行")
        for row in connection.execute(
                """SELECT league, COUNT(DISTINCT fid) n FROM asian_movement
                   GROUP BY league ORDER BY n DESC LIMIT 10"""):
            print(f"  {row['league'] or '(空)':12s} {row['n']}")
        return 0

    fixtures = source.fixtures()
    if args.limit:
        fixtures = dict(list(fixtures.items())[: args.limit])
    print(f"待采集 {len(fixtures)} 场")

    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    stored = 0
    for index, fid in enumerate(fixtures, 1):
        title = source.title_of(fid)
        if not title:
            continue
        home, away, league = split_title(title)
        data = source.asian_for(fid)
        if not data:
            continue
        for book in data["books"]:
            connection.execute(
                """INSERT INTO asian_movement (
                     fid, company, title, home, away, league,
                     opening_home_water, opening_line, opening_line_num, opening_away_water,
                     opening_time, closing_home_water, closing_line, closing_line_num,
                     closing_away_water, closing_time, moves, first_seen, last_seen)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(fid, company) DO UPDATE SET
                     closing_home_water=excluded.closing_home_water,
                     closing_line=excluded.closing_line,
                     closing_line_num=excluded.closing_line_num,
                     closing_away_water=excluded.closing_away_water,
                     closing_time=excluded.closing_time,
                     moves=excluded.moves,
                     last_seen=excluded.last_seen""",
                (fid, book["company"], title, home, away, league,
                 book.get("opening_home_water"), book.get("opening_line_text"),
                 book.get("opening_line"), book.get("opening_away_water"),
                 book.get("opening_time"), book["home_water"], book["line_text"],
                 book.get("line"), book["away_water"], book["time"], book["moves"],
                 stamp, stamp))
            stored += 1
        connection.commit()
        if index % 5 == 0:
            print(f"  {index}/{len(fixtures)}  已写 {stored} 行")

    connection.commit()
    total = connection.execute("SELECT COUNT(*) FROM asian_movement").fetchone()[0]
    print(f"完成：本次写入 {stored} 行，表内共 {total} 行")
    return 0


def run_csv(path: str, budget: float = 420.0) -> int:
    """The Actions path: merge into a committed CSV, keyed on fixture and bookmaker.

    500.com answers this runner slowly and sometimes not at all, and a job that runs past the
    workflow timeout is cancelled before it can commit anything. So the run has a wall-clock
    budget: whatever was gathered before it runs out still gets written.
    """
    started = time.time()
    fixtures = source.fixtures() or {}
    print(f"待采集 {len(fixtures)} 场，预算 {budget:.0f} 秒", flush=True)
    rows = load_csv(path)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    written = 0
    visited = 0
    for index, fid in enumerate(fixtures, 1):
        if time.time() - started > budget:
            print(f"  预算用尽，停在 {index - 1}/{len(fixtures)}", flush=True)
            break
        visited = index
        title = source.title_of(fid)
        if not title:
            continue
        home, away, league = split_title(title)
        data = source.asian_for(fid)
        if not data:
            continue
        for book in data["books"]:
            key = (fid, str(book["company"]))
            existing = rows.get(key) or {}
            row = {
                "fid": fid, "company": book["company"], "title": title,
                "home": home, "away": away, "league": league,
                "opening_home_water": book.get("opening_home_water") or existing.get("opening_home_water", ""),
                "opening_line": book.get("opening_line_text") or existing.get("opening_line", ""),
                "opening_line_num": book.get("opening_line") if book.get("opening_line") is not None
                                    else existing.get("opening_line_num", ""),
                "opening_away_water": book.get("opening_away_water") or existing.get("opening_away_water", ""),
                "opening_time": book.get("opening_time") or existing.get("opening_time", ""),
                "closing_home_water": book["home_water"], "closing_line": book["line_text"],
                "closing_line_num": book.get("line") if book.get("line") is not None else "",
                "closing_away_water": book["away_water"], "closing_time": book["time"],
                "moves": book["moves"],
                "first_seen": existing.get("first_seen") or stamp, "last_seen": stamp,
            }
            rows[key] = row
            written += 1
        if index % 5 == 0:
            print(f"  {index}/{len(fixtures)}  已写 {written} 行  "
                  f"用时 {time.time() - started:.0f}s", flush=True)
    save_csv(path, rows)
    moved = sum(1 for r in rows.values()
                if r.get("opening_line_num") not in ("", None)
                and r.get("closing_line_num") not in ("", None)
                and str(r["opening_line_num"]) != str(r["closing_line_num"]))
    print(f"完成：访问 {visited} 场，写入 {written} 行，CSV 共 {len(rows)} 行，"
          f"其中盘口变动 {moved} 行，用时 {time.time() - started:.0f}s → {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
