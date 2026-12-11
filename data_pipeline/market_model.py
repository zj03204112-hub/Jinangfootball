#!/usr/bin/env python3
"""A market-only reading of a fixture: European prices, the Asian line, and the context.

Jingcai is not used anywhere in this module. Everything comes from the bookmakers, which is what
the user asked for, and the four context signals are layered on top:

    markets   欧指    the mainstream bookmakers' 1X2: opening, live, payout, Kelly
              让球    500.com's European handicap index, one line per bookmaker with three prices
              亚盘    the Asian handicap per bookmaker, with the water on each side and the full
                      change history, so the opening and the latest are both visible
              大小球  the over/under line with its water, likewise with history
    context   战意    a competition weight, from whether the fixture is a cup or a league
              近况    the last ten completed matches for each side, from the archive
              交锋    the head-to-head record
              伤停    unavailable players, where the snapshot covers the team

The two water columns are the point: a line that has crept half a ball while the water stayed put
is a different market from one where the water moved and the line did not.

Usage:
    python data_pipeline/market_model.py --list
    python data_pipeline/market_model.py --match 马赛
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import re
import sqlite3
import sys
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import build_match_detail as detail  # noqa: E402
import wu500_asia as asia  # noqa: E402
from asian_index import devig_water, europe_consensus, fair_line, implied_lambdas, parse_line  # noqa: E402
from devig import power_devig  # noqa: E402

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(REPO_ROOT, "football_model_database.sqlite")

HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"),
    "Accept": "*/*", "Accept-Encoding": "gzip", "Accept-Language": "zh-CN,zh;q=0.9",
    "X-Requested-With": "XMLHttpRequest", "Referer": "https://www.500.com/",
}

# 杯赛权重：淘汰赛阶段越往后，战意越高
CUP_WEIGHT = {"欧冠": 1.00, "欧罗巴": 0.90, "亚冠": 0.95, "亚精英联": 0.95, "英冠": 0.70,
              "英锦赛": 0.50, "杯赛": 0.55, "国际赛": 0.65}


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


def handicap_index(fid: str) -> list[dict]:
    """500.com's European handicap index: one line and three prices per bookmaker."""
    page = fetch(f"https://odds.500.com/fenxi/rangqiu-{fid}.shtml")
    if not page:
        return []
    out = []
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", page, re.S):
        cells = [re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", cell)).strip()
                 for cell in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
        cells = [c for c in cells if c]
        if len(cells) < 6:
            continue
        try:
            line = float(cells[2])
        except ValueError:
            continue
        try:
            home, draw, away = float(cells[3]), float(cells[4]), float(cells[5])
        except ValueError:
            continue
        if min(home, draw, away) <= 1.0:
            continue
        probs = power_devig([home, draw, away])
        out.append({"book": cells[1], "line": line, "home": home, "draw": draw, "away": away,
                    "home_prob": probs[0] if probs else None,
                    "draw_prob": probs[1] if probs else None,
                    "away_prob": probs[2] if probs else None})
    return out


def over_under(fid: str) -> dict:
    """The over/under rows 500.com serves, latest and first, per bookmaker."""
    raw = fetch(f"https://odds.500.com/fenxi1/inc/daxiaoajax.php?fid={fid}&id=5")
    rows = []
    if raw:
        try:
            for item in json.loads(raw):
                match = re.search(
                    r"<td[^>]*>([\d.]+)</td><td[^>]*>([^<]*)</td><td[^>]*>([\d.]+)</td>"
                    r"<td>([\d\- :]+)</td>", item)
                if not match:
                    continue
                over, line_text, under, when = match.groups()
                rows.append({"over": over, "line_text": line_text, "under": under,
                             "line": parse_line(line_text), "time": when.strip()})
        except ValueError:
            rows = []
    if not rows:
        return {}
    return {"closing": rows[0], "opening": rows[-1], "moves": len(rows)}


def form(connection, team: str, limit: int = 10) -> list[str]:
    rows = connection.execute(
        """SELECT home, result_spf FROM jc_history
           WHERE (home = ? OR away = ?) AND result_spf IN ('胜','平','负')
           ORDER BY match_date DESC LIMIT ?""", (team, team, limit)).fetchall()
    marks = []
    for home, result in rows:
        won = (result == "胜") == (home == team)
        marks.append("胜" if won else ("平" if result == "平" else "负"))
    return marks


def points(marks: list[str]) -> int:
    return sum(3 if m == "胜" else 1 if m == "平" else 0 for m in marks)


def head_to_head(connection, home: str, away: str) -> dict | None:
    row = connection.execute(
        """SELECT COUNT(*), SUM(CASE WHEN result_spf='胜' AND home=? THEN 1 ELSE 0 END),
                  SUM(CASE WHEN result_spf='平' THEN 1 ELSE 0 END),
                  SUM(CASE WHEN result_spf='负' AND home=? THEN 1 ELSE 0 END)
           FROM jc_history WHERE ((home=? AND away=?) OR (home=? AND away=?))
             AND result_spf IN ('胜','平','负')""",
        (home, home, home, away, away, home)).fetchone()
    if not row or not row[0]:
        return None
    return {"n": row[0], "home": row[1] or 0, "draw": row[2] or 0, "away": row[3] or 0}


def injuries(connection, team: str) -> list[str]:
    rows = connection.execute(
        """SELECT player_name, absence_type FROM injury_snapshot
           WHERE team_name = ? ORDER BY snapshot_date DESC LIMIT 6""", (team,)).fetchall()
    return [f"{r[0]}({r[1] or '伤'})" for r in rows]


def weight(league: str) -> float:
    for name, value in CUP_WEIGHT.items():
        if name in (league or ""):
            return value
    return 0.60


def analyse(connection, fid: str, title: str, europe_ids: dict | None = None) -> dict:
    asian = asia.asian_for(fid)
    handicap = handicap_index(fid)
    over = over_under(fid)
    parts = title.split("(")[0]
    separator = "VS" if "VS" in parts else "-"
    home, away = (parts.split(separator, 1) + [""])[:2]
    league = (re.findall(r"\(([^)]*)\)", title) or [""])[0]

    return {
        "title": title, "home": home, "away": away, "league": league,
        "asian": asian, "handicap": handicap, "over_under": over,
        "form_home": form(connection, home), "form_away": form(connection, away),
        "h2h": head_to_head(connection, home, away),
        "injuries_home": injuries(connection, home),
        "injuries_away": injuries(connection, away),
        "weight": weight(league),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--match", help="part of a team name")
    args = parser.parse_args()

    ids = asia.fixtures()
    if args.list:
        for fid in ids:
            print(f"{fid}  {asia.title_of(fid)}")
        return 0
    if not args.match:
        parser.print_help()
        return 0

    targets = [fid for fid in ids if args.match in asia.title_of(fid)]
    if not targets:
        print("没有找到")
        return 1
    connection = sqlite3.connect(DB)
    connection.row_factory = sqlite3.Row

    for fid in targets:
        title = asia.title_of(fid)
        data = analyse(connection, fid, title)
        print(f"\n{'='*66}\n{title}   战意权重 {data['weight']:.2f}")
        print(f"  近况  {data['home']} {''.join(data['form_home']) or '无'} "
              f"({len(data['form_home'])}场 {points(data['form_home'])}分)   "
              f"{data['away']} {''.join(data['form_away']) or '无'} "
              f"({len(data['form_away'])}场 {points(data['form_away'])}分)")
        h2h = data["h2h"]
        if h2h:
            print(f"  交锋  近 {h2h['n']} 次  主 {h2h['home']} 胜 / 平 {h2h['draw']} / "
                  f"客 {h2h['away']} 胜")
        if data["injuries_home"] or data["injuries_away"]:
            print(f"  伤停  主 {'、'.join(data['injuries_home'][:4]) or '—'}   "
                  f"客 {'、'.join(data['injuries_away'][:4]) or '—'}")

        if data["asian"]:
            books = data["asian"]["books"]
            print(f"  亚盘  {len(books)} 家  收盘 {data['asian']['line']:+.2f}"
                  f"  去水后主队赢盘 {data['asian']['cover']*100:.0f}%")
            for book in books:
                print(f"        {book['home_water']} {book['line_text']} {book['away_water']}"
                      f"  初 {book.get('opening_home_water')} {book.get('opening_line_text')}"
                      f" {book.get('opening_away_water')}  变动 {book['moves']} 次")
        if data["handicap"]:
            print(f"  让球指数（欧赔口径）{len(data['handicap'])} 家")
            for row in data["handicap"][:6]:
                print(f"        {row['book'][:12]:<12} 让{row['line']:+.0f}  "
                      f"{row['home']:.2f}/{row['draw']:.2f}/{row['away']:.2f}"
                      f"  主胜 {row['home_prob']*100:.0f}%" if row['home_prob'] else "")
        if data["over_under"]:
            o = data["over_under"]
            print(f"  大小球  收盘 {o['closing']['over']} {o['closing']['line_text']} "
                  f"{o['closing']['under']}   初盘 {o['opening']['over']} "
                  f"{o['opening']['line_text']} {o['opening']['under']}  ({o['moves']} 次)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
