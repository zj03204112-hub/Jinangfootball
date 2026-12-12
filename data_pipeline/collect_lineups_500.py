#!/usr/bin/env python3
"""Record the predicted line-up for each fixture, which is the only reliable availability signal left.

FotMob used to supply a per-team list of unavailable players. It now answers 401 without a signed
header, and the usual substitutes are all worse: titan007's analysis pages are unreachable both here
and from GitHub's runners, nowscore renders client-side, and 500.com's data page carries no injury
field at all.

What 500 does publish, before kick-off, is 预计阵容 — the predicted XI and the bench, with a stable
player id for each name. That is enough for the question the model actually needs answered: has a
player who normally starts disappeared from the squad? Collecting it daily builds the baseline
needed to answer that, and a regular absent from both the XI and the bench is, for modelling
purposes, unavailable.

Table: team_lineup, one row per fixture, team and player.
This has to run where odds.500.com is reachable — GitHub's runners cannot see that host.

Usage:
    python data_pipeline/collect_lineups_500.py
    python data_pipeline/collect_lineups_500.py --report
"""

from __future__ import annotations

import argparse
import gzip
import os
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import wu500_asia as source  # noqa: E402

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(REPO_ROOT, "football_model_database.sqlite")

HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"),
    "Accept": "text/html", "Accept-Encoding": "gzip",
    "Accept-Language": "zh-CN,zh;q=0.9", "Referer": "https://odds.500.com/",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS team_lineup (
  fid         TEXT NOT NULL,
  team        TEXT NOT NULL,
  side        TEXT NOT NULL,          -- home / away
  player_id   TEXT NOT NULL,
  player_name TEXT,
  shirt_no    TEXT,
  position    TEXT,
  is_starter  INTEGER NOT NULL,       -- 1 = 首发, 0 = 替补
  formation   TEXT,
  title       TEXT,
  captured_at TEXT,
  PRIMARY KEY (fid, side, player_id)
);
CREATE INDEX IF NOT EXISTS idx_lineup_team ON team_lineup(team, captured_at);
"""


def fetch(url: str, timeout: int = 20) -> str | None:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(urllib.request.Request(url, headers=HEADERS), timeout=timeout) as response:
            raw = response.read()
            if response.headers.get("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError):
        return None
    for encoding in ("gb18030", "utf-8"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def parse_lineups(page: str) -> dict[str, dict]:
    """Split the predicted line-ups into the home block and the away block.

    Each team block holds one table whose rows carry both a starter (first cell) and a substitute
    (second cell); the two are not home and away. The 伤停阵容 rows that follow are usually empty —
    "暂无伤停人员" — so the line-up itself is the availability signal.
    """
    anchor = page.find('id="shuju-lineup"')
    if anchor < 0:
        return {}
    section = page[anchor:]
    cut = section.find('id="shuju-analysis"')
    if cut > 0:
        section = section[:cut]

    out = {}
    for side, marker in (("home", 'class="team_a"'), ("away", 'class="team_b"')):
        start = section.find(marker)
        if start < 0:
            continue
        end = len(section)
        for other in ('class="team_a"', 'class="team_b"'):
            nxt = section.find(other, start + 10)
            if 0 < nxt < end:
                end = nxt
        block = section[start:end]

        label = ""
        name = re.search(r'<div class="team_name">([^<]*)</div>', block)
        if name:
            label = re.sub(r"\s+", " ", name.group(1)).replace("&nbsp;", " ").strip()
        players = []
        for row in re.finditer(r'<tr class="shuju-lineup-starters"[^>]*>(.*?)</tr>', block, re.S):
            cells = re.findall(r'<td[^>]*>(.*?)</td>', row.group(1), re.S)
            for index, cell in enumerate(cells):
                for player in re.finditer(
                        r'data-player-id="(\d+)".*?<span class="td_sp3">(\d*)</span>.*?'
                        r'class="shuju-lineup-name" title="([^"]*)".*?'
                        r'class="shuju-lineup-position">([^<]*)<', cell, re.S):
                    players.append({"id": player.group(1), "shirt": player.group(2).strip(),
                                    "name": player.group(3).strip(), "position": player.group(4).strip(),
                                    "starter": 1 if index == 0 else 0})
        missing = []
        for row in re.finditer(r'<tr class="shuju-lineup-missing">(.*?)</tr>', block, re.S):
            if "shuju-lineup-missing-empty" in row.group(1):
                continue
            for player in re.finditer(
                    r'data-player-id="(\d+)".*?class="shuju-lineup-name" title="([^"]*)"',
                    row.group(1), re.S):
                missing.append({"id": player.group(1), "name": player.group(2).strip()})
        out[side] = {"team": label.split("阵型")[0].strip(), "formation": label,
                     "players": players, "missing": missing}
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", action="store_true")
    parser.add_argument("--budget", type=float, default=600.0)
    args = parser.parse_args()

    connection = sqlite3.connect(DB)
    connection.executescript(SCHEMA)
    connection.row_factory = sqlite3.Row

    if args.report:
        rows = connection.execute(
            """SELECT COUNT(*) n, COUNT(DISTINCT fid) f, COUNT(DISTINCT player_id) p
               FROM team_lineup""").fetchone()
        print(f"team_lineup: {rows['n']} 行 / {rows['f']} 场 / {rows['p']} 名球员")
        for row in connection.execute(
                """SELECT fid, COUNT(*) n FROM team_lineup GROUP BY fid
                   ORDER BY MAX(captured_at) DESC LIMIT 3"""):
            print(f"  {row['fid']}: {row['n']} 人")
        return 0

    fixtures = source.fixtures() or {}
    print(f"待采集 {len(fixtures)} 场，预算 {args.budget:.0f}s", flush=True)
    started = time.time()
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    stored = visited = 0
    for index, fid in enumerate(fixtures, 1):
        if time.time() - started > args.budget:
            print(f"  预算用尽，停在 {index - 1}/{len(fixtures)}", flush=True)
            break
        visited = index
        page = fetch(f"https://odds.500.com/fenxi/shuju-{fid}.shtml")
        if not page:
            continue
        data = parse_lineups(page)
        title = source.title_of(fid) or ""
        if not any(data[side]["players"] for side in ("home", "away")):
            continue
        for side in ("home", "away"):
            team = data[side]["team"] or (title.split("VS")[0] if side == "home" else title.split("VS")[-1])
            for player in data[side]["players"]:
                connection.execute(
                    """INSERT INTO team_lineup (fid, team, side, player_id, player_name, shirt_no,
                                                position, is_starter, formation, title, captured_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?)
                       ON CONFLICT(fid, side, player_id) DO UPDATE SET
                         is_starter=excluded.is_starter, captured_at=excluded.captured_at""",
                    (fid, team.strip(), side, player["id"], player["name"], player["shirt"],
                     player["position"], player["starter"], data[side]["formation"], title, stamp))
                stored += 1
        connection.commit()
        if index % 5 == 0:
            print(f"  {index}/{len(fixtures)}  {stored} 人  用时 {time.time()-started:.0f}s", flush=True)

    connection.commit()
    total = connection.execute("SELECT COUNT(*) FROM team_lineup").fetchone()[0]
    print(f"完成：访问 {visited} 场，写入 {stored} 行，表内共 {total} 行，"
          f"用时 {time.time()-started:.0f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
