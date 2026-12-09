#!/usr/bin/env python3
"""Pull Bet365's full 1X2 price history from titan007 and cut it at the requested time nodes.

titan007 publishes, per fixture, a JavaScript file that carries

    game        one entry per bookmaker: company, odds id, name, opening 1X2, live 1X2
    gameDetail  one entry per bookmaker keyed by that odds id, holding every recorded change
                as  home|draw|away|MM-DD HH:MM|kelly*3|year  joined by ';'

so the opening price, the live price and every intermediate change are all in one 280 KB
response. That is enough to reconstruct 初盘, T-24h, T-12h, T-6h, T-1h, T-30min and 即时盘
exactly, rather than approximating them from snapshots we took ourselves.

Fixtures are found through the titan007 home page, which links the odds page of every match it
is currently covering; the fixture's Chinese team names and kick-off come back in the same file,
which is how the rows are tied to the jingcai match numbers.

Usage:
    python data_pipeline/collect_bet365_history.py --match-today
    python data_pipeline/collect_bet365_history.py --nodes
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(REPO_ROOT, "football_model_database.sqlite")
HOME = "https://www.titan007.com/"
DATA = "https://1x2d.titan007.com/{id}.js"
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                         "Chrome/120 Safari/537.36",
           "Accept": "*/*", "Accept-Encoding": "gzip", "Referer": "https://www.titan007.com/"}
NODES = (("t24", 24.0), ("t12", 12.0), ("t6", 6.0), ("t1", 1.0), ("t30", 0.5))

SCHEMA = """
CREATE TABLE IF NOT EXISTS bet365_history (
  schedule_id  TEXT NOT NULL,
  league_cn    TEXT,
  home_cn      TEXT,
  away_cn      TEXT,
  kickoff      TEXT,
  odds_id      TEXT,
  opening      TEXT,
  live         TEXT,
  changes      INTEGER,
  history      TEXT,
  fetched_at   TEXT,
  PRIMARY KEY (schedule_id)
);
CREATE INDEX IF NOT EXISTS idx_b365h_teams ON bet365_history(home_cn, away_cn);

CREATE TABLE IF NOT EXISTS bet365_nodes2 (
  match_date   TEXT NOT NULL,
  match_num    TEXT NOT NULL,
  home         TEXT,
  away         TEXT,
  kickoff      TEXT,
  schedule_id  TEXT,
  opening_home REAL, opening_draw REAL, opening_away REAL,
  t24_home REAL, t24_draw REAL, t24_away REAL,
  t12_home REAL, t12_draw REAL, t12_away REAL,
  t6_home  REAL, t6_draw  REAL, t6_away  REAL,
  t1_home  REAL, t1_draw  REAL, t1_away  REAL,
  t30_home REAL, t30_draw REAL, t30_away REAL,
  live_home REAL, live_draw REAL, live_away REAL,
  changes      INTEGER,
  built_at     TEXT,
  PRIMARY KEY (match_date, match_num)
);
"""


def log(message: str) -> None:
    print(message, flush=True)


def fetch(url: str, timeout: int = 30) -> bytes | None:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(urllib.request.Request(url, headers=HEADERS), timeout=timeout) as response:
            raw = response.read()
            if response.headers.get("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)
            return raw
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError):
        return None


def schedule_ids() -> list[str]:
    raw = fetch(HOME, timeout=40)
    if not raw:
        return []
    body = raw.decode("utf-8", "replace")
    return sorted(set(re.findall(r"oddslist/(\d{5,8})\.htm", body)))


def parse_script(body: str) -> dict | None:
    def variable(name: str) -> str | None:
        match = re.search(rf'var\s+{name}\s*=\s*"([^"]*)"', body)
        return match.group(1) if match else None

    kickoff_raw = variable("MatchTime")
    home = variable("hometeam_cn")
    away = variable("guestteam_cn")
    league = variable("matchname_cn")
    if not (kickoff_raw and home and away):
        return None
    # MatchTime looks like "2026,11-1,07,21,10,00": year, month-quirk, day, hour, minute, second.
    parts = [x for x in kickoff_raw.split(",") if x.strip()]
    kickoff = None
    if len(parts) >= 6:
        try:
            year = int(parts[0])
            month = int(parts[1].split("-")[0])
            day = int(parts[2])
            hour, minute, second = (int(x) for x in parts[3:6])
            # MatchTime is UTC; the change list is stamped in the same zone.
            kickoff = datetime(year, month, day, hour, minute, second, tzinfo=timezone.utc)
        except (ValueError, IndexError):
            kickoff = None

    match = re.search(r'var\s+game=Array\((.*?)\);', body, re.S)
    games = re.findall(r'"([^"]+)"', match.group(1)) if match else []
    bet365 = next((entry for entry in games if "Bet 365" in entry), None)
    if not bet365:
        return None
    fields = bet365.split("|")
    if len(fields) < 14:
        return None
    odds_id = fields[1]
    opening = [fields[3], fields[4], fields[5]]
    live = [fields[11], fields[12], fields[13]]

    detail = re.search(r'gameDetail=Array\((.*?)\);', body, re.S)
    entries = re.findall(r'"([^"]+)"', detail.group(1)) if detail else []
    history = []
    for entry in entries:
        if not entry.startswith(odds_id + "^"):
            continue
        blob = entry.split("^", 1)[1]
        for piece in blob.split(";"):
            cells = piece.split("|")
            if len(cells) < 4:
                continue
            try:
                h, d, a = (float(cells[0]), float(cells[1]), float(cells[2]))
            except ValueError:
                continue
            history.append({"h": h, "d": d, "a": a, "at": cells[3], "year": cells[7]
                            if len(cells) > 7 else None})
        break
    return {"league": league, "home": home, "away": away, "kickoff": kickoff,
            "odds_id": odds_id, "opening": opening, "live": live, "history": history}


def store(connection, schedule_id: str, parsed: dict, stamp: str) -> None:
    connection.execute("""
        INSERT INTO bet365_history (schedule_id, league_cn, home_cn, away_cn, kickoff,
                                    odds_id, opening, live, changes, history, fetched_at)
        VALUES (?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(schedule_id) DO UPDATE SET
          kickoff=excluded.kickoff, league_cn=excluded.league_cn,
          home_cn=excluded.home_cn, away_cn=excluded.away_cn,
          opening=excluded.opening, live=excluded.live, changes=excluded.changes,
          history=excluded.history, fetched_at=excluded.fetched_at""", (
        schedule_id, parsed["league"], parsed["home"], parsed["away"],
        parsed["kickoff"].isoformat() if parsed["kickoff"] else None, parsed["odds_id"],
        ",".join(parsed["opening"]), ",".join(parsed["live"]), len(parsed["history"]),
        json.dumps(parsed["history"], ensure_ascii=False), stamp))


def collect(connection, limit: int | None, only: str | None) -> tuple[int, int]:
    ids = schedule_ids()
    if only:
        ids = [x for x in ids if x == only]
    if limit:
        ids = ids[:limit]
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    seen = stored = 0
    for schedule_id in ids:
        raw = fetch(DATA.format(id=schedule_id))
        if not raw:
            continue
        seen += 1
        body = raw.decode("utf-8", "replace").lstrip("\ufeff")
        parsed = parse_script(body)
        if not parsed:
            continue
        store(connection, schedule_id, parsed, stamp)
        stored += 1
        if seen % 25 == 0:
            connection.commit()
            log(f"  ... {seen} 个已抓，{stored} 个存库")
        time.sleep(0.15)
    connection.commit()
    return seen, stored



def date_ids(day: str) -> list[str]:
    """Match ids listed on titan007's schedule page for a calendar date (YYYYMMDD)."""
    url = f"https://bf.titan007.com/football/Next_{day}.htm"
    raw = fetch(url, timeout=40)
    if not raw:
        return []
    body = raw.decode("utf-8", "replace")
    return sorted(set(re.findall(r"\b(2\d{6})\b", body)))


def backfill(connection, start: str, end: str, budget: int = 260) -> tuple[int, int]:
    """Walk dates, fetch only the fixtures the archive is still missing."""
    import datetime as _dt
    wanted: dict[str, set[tuple[str, str]]] = {}
    for row in connection.execute(
            "SELECT match_date, home, away FROM prematch_freeze"):
        wanted.setdefault(row["match_date"], set()).add((row["home"], row["away"]))
    have = set()
    for row in connection.execute("SELECT home_cn, away_cn FROM bet365_history"):
        have.add((row["home_cn"], row["away_cn"]))

    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    seen = stored = 0
    cursor = _dt.date.fromisoformat(start)
    stop = _dt.date.fromisoformat(end)
    while cursor <= stop:
        key = cursor.isoformat()
        targets = wanted.get(key, set())
        if not targets:
            cursor += _dt.timedelta(days=1)
            continue
        missing = {pair for pair in targets if pair not in have}
        if not missing:
            cursor += _dt.timedelta(days=1)
            continue
        ids = date_ids(cursor.strftime("%Y%m%d"))
        looked = 0
        for schedule_id in ids:
            if not missing:
                break
            if looked >= budget:
                break
            raw = fetch(DATA.format(id=schedule_id))
            looked += 1
            seen += 1
            if raw:
                body = raw.decode("utf-8", "replace").lstrip("\ufeff")
                parsed = parse_script(body)
                if parsed:
                    store(connection, schedule_id, parsed, stamp)
                    stored += 1
                    pair = (parsed["home"], parsed["away"])
                    if pair in missing:
                        missing.discard(pair)
                        have.add(pair)
            if looked % 10 == 0:
                connection.commit()
            time.sleep(0.08)
        connection.commit()
        log(f"  {key}: 目标 {len(targets)}，缺 {len(missing)}（扫了 {looked} 个 id）")
        cursor += _dt.timedelta(days=1)
    return seen, stored


def similarity(left: str, right: str) -> float:
    """Character overlap, enough to bridge 国米 / 国际米兰 and similar abbreviations."""
    a = set(left or "")
    b = set(right or "")
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def match_fixture(home: str, away: str, index: dict) -> dict | None:
    direct = index.get((home, away))
    if direct:
        return direct
    best = None
    best_score = 0.0
    for (candidate_home, candidate_away), row in index.items():
        score = (similarity(home, candidate_home) + similarity(away, candidate_away)) / 2
        if score > best_score:
            best_score, best = score, row
    return best if best_score >= 0.5 else None


def build_nodes(connection) -> int:
    """Cut each stored history at the requested distances before kick-off."""
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    pick = {}
    pending = [dict(r) for r in connection.execute(
        """SELECT match_date, match_num, home, away FROM prematch_freeze""")]
    history = [dict(r) for r in connection.execute(
        """SELECT schedule_id, home_cn, away_cn, kickoff, opening, live, changes, history
           FROM bet365_history""")]
    index = {}
    for row in history:
        index[(row["home_cn"], row["away_cn"])] = row
    written = 0
    for fixture in pending:
        row = match_fixture(fixture["home"], fixture["away"], index)
        if not row or not row["kickoff"]:
            continue
        try:
            kickoff = datetime.fromisoformat(row["kickoff"])
        except ValueError:
            continue
        changes = json.loads(row["history"] or "[]")
        points = []
        for change in changes:
            try:
                at = datetime.strptime(f"{change.get('year')}-{change['at']}", "%Y-%m-%d %H:%M")
                at = at.replace(tzinfo=timezone.utc)
            except (ValueError, TypeError):
                continue
            points.append((at, change))
        points.sort(key=lambda item: item[0])
        if not points:
            continue
        opening = points[0][1]
        live = points[-1][1]
        values = {"opening": (opening["h"], opening["d"], opening["a"]),
                  "live": (live["h"], live["d"], live["a"])}
        for name, hours in NODES:
            target = kickoff - timedelta(hours=hours)
            candidates = [(at, ch) for at, ch in points if at <= target]
            if candidates:
                chosen = candidates[-1][1]
                values[name] = (chosen["h"], chosen["d"], chosen["a"])
            else:
                values[name] = (None, None, None)
        flat = []
        for key in ("opening", "t24", "t12", "t6", "t1", "t30", "live"):
            flat.extend(values.get(key, (None, None, None)))
        connection.execute("""
            INSERT INTO bet365_nodes2 (match_date, match_num, home, away, kickoff, schedule_id,
              opening_home, opening_draw, opening_away,
              t24_home, t24_draw, t24_away, t12_home, t12_draw, t12_away,
              t6_home, t6_draw, t6_away, t1_home, t1_draw, t1_away,
              t30_home, t30_draw, t30_away, live_home, live_draw, live_away,
              changes, built_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(match_date, match_num) DO UPDATE SET
              opening_home=excluded.opening_home, opening_draw=excluded.opening_draw,
              opening_away=excluded.opening_away,
              t24_home=excluded.t24_home, t24_draw=excluded.t24_draw, t24_away=excluded.t24_away,
              t12_home=excluded.t12_home, t12_draw=excluded.t12_draw, t12_away=excluded.t12_away,
              t6_home=excluded.t6_home, t6_draw=excluded.t6_draw, t6_away=excluded.t6_away,
              t1_home=excluded.t1_home, t1_draw=excluded.t1_draw, t1_away=excluded.t1_away,
              t30_home=excluded.t30_home, t30_draw=excluded.t30_draw, t30_away=excluded.t30_away,
              live_home=excluded.live_home, live_draw=excluded.live_draw,
              live_away=excluded.live_away, changes=excluded.changes,
              built_at=excluded.built_at""", [
            fixture["match_date"], fixture["match_num"], fixture["home"], fixture["away"],
            row["kickoff"], row["schedule_id"], *flat, row["changes"], stamp])
        written += 1
    connection.commit()
    return written


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--only", default=None, help="single titan007 schedule id")
    parser.add_argument("--nodes", action="store_true", help="only rebuild the node view")
    parser.add_argument("--backfill", nargs=2, metavar=("START", "END"),
                        help="walk historical schedule pages between two dates")
    args = parser.parse_args()

    connection = sqlite3.connect(DB, timeout=30)
    connection.row_factory = sqlite3.Row
    connection.executescript(SCHEMA)

    if args.backfill:
        seen, stored = backfill(connection, args.backfill[0], args.backfill[1])
        log(f"回填: 扫 {seen} 个 id，命中存库 {stored} 场")
    elif not args.nodes:
        seen, stored = collect(connection, args.limit, args.only)
        log(f"titan007: 抓取 {seen} 场，存库 {stored} 场")
    written = build_nodes(connection)
    log(f"nodes: {written} 场")
    for row in connection.execute("""
            SELECT match_num, home, away, opening_home, opening_draw, opening_away,
                   live_home, live_draw, live_away, changes
            FROM bet365_nodes2 ORDER BY match_date DESC, match_num LIMIT 8"""):
        log(f"  {row[0]} {row[1]}-{row[2]}  初盘 {row[3]}/{row[4]}/{row[5]}  "
            f"即时 {row[6]}/{row[7]}/{row[8]}  ({row[9]} 次变赔)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
