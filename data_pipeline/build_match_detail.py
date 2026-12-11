#!/usr/bin/env python3
"""Build the per-match detail bundle that backs the two-pane page.

For every fixture in the published window this collects, where the sources allow it:

    欧指    the major bookmakers' opening and live 1X2 prices, along with the implied
            probabilities, the payout rate and Kelly indices. titan007 publishes around three
            hundred companies per fixture in one file; a preferred list picks the mainstream ones.
    亚指    500.com publishes three companies for the Asian line (澳门, 立博, Bet365) with the
            line and both water levels.
    战绩    recent results and the head-to-head record, from the local archive.
    情报    the unavailable-player snapshot, when one exists for either side.
    排名    league position, computed from the results in the archive where the league has enough
            fixtures; otherwise reported as unavailable.

Output: docs/odds/matches.json, one object per fixture, keyed by date and match number.

Usage:
    python data_pipeline/build_match_detail.py
    python data_pipeline/build_match_detail.py --days 3
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import re
import sqlite3
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
import time
from datetime import date, datetime, timedelta, timezone

from archive_odds import business_day

sys_path = os.path.dirname(os.path.abspath(__file__))
import sys as _sys
_sys.path.insert(0, sys_path)
try:
    import honghuo
except Exception:  # 没有加密支持时排名退回推算
    honghuo = None

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(REPO_ROOT, "football_model_database.sqlite")
OUT_DIR = os.path.join(REPO_ROOT, "docs", "odds")
OUT_FILE = os.path.join(OUT_DIR, "matches.json")
CONTEXT_FILE = os.path.join(OUT_DIR, "context.json")
TABLES_FILE = os.path.join(OUT_DIR, "tables_cache.json")

FIVE = "https://www.500.com/static/public/jczq/xml/hisdata/{year}/{mmdd}/{name}.xml"
TITAN = "https://1x2d.titan007.com/{id}.js"
HEADERS_500 = {"User-Agent": "Mozilla/5.0", "Referer": "https://trade.500.com/",
               "Accept": "*/*", "Accept-Encoding": "gzip"}
HEADERS_TITAN = {"User-Agent": "Mozilla/5.0", "Accept": "*/*",
                 "Referer": "https://www.titan007.com/"}

# 主流公司，按名字片段匹配；匹配不到就按返还率补足
PREFERRED = [
    ("Bet 365", "Bet365"), ("Macauslot", "澳门"), ("Crown", "皇冠"), ("William Hill", "威廉希尔"),
    ("Ladbrokes", "立博"), ("Pinnacle", "平博"), ("10BET", "10BET"), ("Interwetten", "Interwetten"),
    ("SNAI", "SNAI"), ("bwin", "bwin"), ("Easybets", "易胜博"), ("BetVictor", "伟德"),
    ("Mansion", "明陞"), ("12bet", "12bet"), ("Sbobet", "利记"), ("1xBet", "1xBet"),
]
WANTED = 10


def fetch(url: str, headers: dict, timeout: int = 30) -> bytes | None:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(urllib.request.Request(url, headers=headers), timeout=timeout) as response:
            raw = response.read()
            if response.headers.get("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)
            return raw
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError):
        return None


def parse_titan(text: str) -> list[dict]:
    """The file holds one pipe-delimited row per bookmaker."""
    match = re.search(r"game\s*=\s*Array\((.*?)\);", text, re.S)
    if not match:
        return []
    companies = []
    for row in re.findall(r'"([^"]*)"', match.group(1)):
        parts = row.split("|")
        if len(parts) < 22:
            continue

        def number(index):
            try:
                return float(parts[index])
            except (IndexError, ValueError):
                return None

        # 文件里的中文名有部分被打了星号，优先用英文名映射到标准中文名
        english = (parts[2] or "").strip()
        label = next((cn for needle, cn in PREFERRED if needle.lower() in english.lower()), "")
        companies.append({
            "id": parts[0],
            "name": label or english or parts[21],
            "name_en": english,
            "open": [number(3), number(4), number(5)],
            "open_prob": [number(6), number(7), number(8)],
            "open_return": number(9),
            "live": [number(10), number(11), number(12)],
            "live_prob": [number(13), number(14), number(15)],
            "live_return": number(16),
            "kelly": [number(17), number(18), number(19)],
            "updated": parts[20],
        })
    return [c for c in companies if c["open"][0] and c["live"][0]]


def pick_mainstream(companies: list[dict]) -> list[dict]:
    chosen, seen = [], set()
    for needle, _ in PREFERRED:
        for company in companies:
            if company["id"] in seen:
                continue
            if needle.lower() in (company["name_en"] or "").lower() or \
               needle in (company["name"] or ""):
                chosen.append(company)
                seen.add(company["id"])
                break
    if len(chosen) < WANTED:
        for company in sorted(companies, key=lambda c: -(c["live_return"] or 0)):
            if company["id"] in seen:
                continue
            chosen.append(company)
            seen.add(company["id"])
            if len(chosen) >= WANTED:
                break
    return chosen[:WANTED]


def five_day(day: date) -> tuple[dict, dict]:
    def parse(name):
        raw = fetch(FIVE.format(year=day.strftime("%Y"), mmdd=day.strftime("%m%d"), name=name),
                    HEADERS_500)
        if not raw:
            return None
        if raw.lstrip()[:60].lower().startswith(b"<script"):
            return None
        try:
            return ET.fromstring(raw)
        except ET.ParseError:
            return None

    fixtures, detail = {}, {}
    root = parse("match")
    if root is not None:
        for node in root.iter("match"):
            fixtures[node.get("matchnum") or ""] = dict(node.attrib)
    root = parse("odds")
    if root is not None:
        for node in root.iter("match"):
            entry = {"id": node.get("id")}
            for tag in ("europe", "asian", "dxq"):
                child = node.find(tag)
                if child is not None:
                    entry[tag] = dict(child.attrib)
            detail[node.get("id") or ""] = entry
    return fixtures, detail


EURO_LABELS = {"avg": "百家均值", "wl": "威廉希尔", "am": "澳门", "lb": "立博",
               "bet365": "Bet365", "hg": "皇冠"}


def europe_rows(entry: dict) -> list[dict]:
    node = entry.get("europe") or {}
    rows = []
    for key, label in EURO_LABELS.items():
        value = node.get(key)
        if not value:
            continue
        parts = value.split(",")
        if len(parts) != 3:
            continue
        rows.append({"book": label, "home": parts[0], "draw": parts[1], "away": parts[2]})
    return rows


def asian_rows(entry: dict) -> list[dict]:
    """500.com names the three Asian bookmakers in the attributes of one node."""
    node = entry.get("asian") or {}
    labels = {"am": "澳门", "lb": "立博", "bet365": "Bet365", "hg": "皇冠"}
    rows = []
    for key, label in labels.items():
        value = node.get(key)
        if not value:
            continue
        parts = value.split(",")
        if len(parts) != 3:
            continue
        rows.append({"book": label, "water_home": parts[0], "line": parts[1], "water_away": parts[2]})
    return rows


def overunder_rows(entry: dict) -> list[dict]:
    node = entry.get("dxq") or {}
    labels = {"bet365": "Bet365", "am": "澳门", "lb": "立博", "hg": "皇冠"}
    rows = []
    for key, label in labels.items():
        value = node.get(key)
        if not value:
            continue
        parts = value.split(",")
        if len(parts) != 3:
            continue
        rows.append({"book": label, "water_over": parts[0], "line": parts[1], "water_under": parts[2]})
    return rows


def form(connection, team: str, before: str, limit: int = 5) -> list[str]:
    rows = [dict(r) for r in connection.execute(
        """SELECT match_date, home, away, result_spf FROM jc_history
           WHERE (home = ? OR away = ?) AND result_spf IN ('胜','平','负') AND match_date < ?
           ORDER BY match_date DESC LIMIT ?""", (team, team, before, limit))]
    marks = []
    for row in rows:
        won = (row["result_spf"] == "胜") == (row["home"] == team)
        marks.append("胜" if won else ("平" if row["result_spf"] == "平" else "负"))
    return marks


def head_to_head(connection, home: str, away: str, before: str) -> dict | None:
    row = connection.execute(
        """SELECT COUNT(*) AS n,
                  SUM(CASE WHEN result_spf='胜' AND home=? THEN 1 ELSE 0 END) AS home_win,
                  SUM(CASE WHEN result_spf='负' AND home=? THEN 1 ELSE 0 END) AS away_win,
                  SUM(CASE WHEN result_spf='平' THEN 1 ELSE 0 END) AS draw
           FROM jc_history
           WHERE ((home=? AND away=?) OR (home=? AND away=?)) AND result_spf IN ('胜','平','负')""",
        (home, home, home, away, away, home)).fetchone()
    if not row or not row[0]:
        return None
    return {"n": row[0], "home_win": row[1] or 0, "draw": row[2] or 0, "away_win": row[3] or 0}


def injuries(connection, team: str) -> list[dict]:
    rows = connection.execute(
        """SELECT player_name, absence_type, position_id, expected_return, snapshot_date
           FROM injury_snapshot WHERE team_name = ?
           ORDER BY snapshot_date DESC LIMIT 8""", (team,)).fetchall()
    return [{"player": r[0], "reason": r[1], "position": r[2], "return": r[3], "date": r[4]}
            for r in rows]


def standings(connection, league: str) -> list[dict]:
    """Points and goal difference over the current season, from the archive's own results."""
    rows = connection.execute(
        """SELECT home, away, home_score, away_score FROM jc_history
           WHERE league = ? AND result_spf IN ('胜','平','负') AND match_date >= '2026-07-01'""",
        (league,)).fetchall()
    table: dict[str, dict] = {}
    for home, away, hg, ag in rows:
        for team, scored, conceded in ((home, hg, ag), (away, ag, hg)):
            entry = table.setdefault(team, {"team": team, "played": 0, "won": 0, "drawn": 0,
                                            "lost": 0, "for": 0, "against": 0, "points": 0})
            entry["played"] += 1
            entry["for"] += scored or 0
            entry["against"] += conceded or 0
            if scored > conceded:
                entry["won"] += 1
                entry["points"] += 3
            elif scored == conceded:
                entry["drawn"] += 1
                entry["points"] += 1
            else:
                entry["lost"] += 1
    ordered = sorted(table.values(), key=lambda e: (-e["points"], -(e["for"] - e["against"])))
    for index, entry in enumerate(ordered, 1):
        entry["rank"] = index
        entry["diff"] = entry["for"] - entry["against"]
    return ordered


def load_tables() -> dict:
    if os.path.exists(TABLES_FILE):
        try:
            with open(TABLES_FILE, encoding="utf-8") as handle:
                return json.load(handle)
        except (ValueError, OSError):
            return {}
    return {}


def official_table(cache: dict, league: str, fresh_hours: float = 12.0) -> list[dict]:
    """Fetch the official league table, reusing the cache for a while.

    honghuo66 refuses an address that asks too often, so a miss costs a request, a hit costs none,
    and any failure falls back to whatever is cached.
    """
    if honghuo is None or not league:
        return []
    cached = cache.get(league) or {}
    stamp = cached.get("fetched_at") or 0
    if cached.get("rows") and (time.time() - stamp) < fresh_hours * 3600:
        return cached["rows"]
    try:
        tournament_id = honghuo.find(league)
        if not tournament_id:
            return cached.get("rows") or []
        season_id = honghuo.current_season(tournament_id)
        if not season_id:
            return cached.get("rows") or []
        rows = honghuo.table(tournament_id, season_id)
        cache[league] = {"tournament_id": tournament_id, "season_id": season_id,
                         "fetched_at": time.time(), "rows": rows}
        print(f"  honghuo: {league} 官方榜 {len(rows)} 行")
        return rows
    except Exception as error:
        print(f"  honghuo: {league} 失败（{str(error)[:60]}），用缓存")
        return cached.get("rows") or []


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=2, help="fixtures from the last N days")
    parser.add_argument("--limit", type=int, default=40)
    args = parser.parse_args()

    # GitHub Actions 上没有本地数据库，所以战绩/排名/伤停从预计算的 context.json 读
    has_db = False
    connection = None
    context = {}
    if os.path.exists(DB):
        # 仓库里也有一份数据库，但它不一定带着分析层需要的表，所以要试一下再决定
        try:
            connection = sqlite3.connect(DB)
            connection.row_factory = sqlite3.Row
            connection.execute("SELECT 1 FROM jc_history LIMIT 1").fetchone()
            has_db = True
        except sqlite3.Error:
            connection = None
            has_db = False
    if not has_db and os.path.exists(CONTEXT_FILE):
        with open(CONTEXT_FILE, encoding="utf-8") as handle:
            context = json.load(handle)
    elif os.path.exists(CONTEXT_FILE):
        with open(CONTEXT_FILE, encoding="utf-8") as handle:
            context = json.load(handle)

    today = (datetime.now(timezone.utc) + timedelta(hours=8)).date()
    wanted_dates = {(today - timedelta(days=offset)).isoformat() for offset in range(args.days)}

    # 比赛清单以归档 CSV 为准：它含在售场次，而 prematch_freeze 只有已完赛的
    import csv as _csv
    archive = os.path.join(REPO_ROOT, "data", "odds_archive", "odds_open_close.csv")
    if not os.path.exists(archive):
        archive = os.path.join(OUT_DIR, "odds_open_close.csv")
    # 球探的比赛 id：数据库里优先，缺了再看缓存
    schedule_map: dict[str, str] = {}
    if has_db:
        try:
            for node in connection.execute(
                    """SELECT match_date, match_num, schedule_id FROM bet365_nodes2
                       WHERE schedule_id IS NOT NULL"""):
                schedule_map[f"{node['match_date']}|{node['match_num']}"] = str(node["schedule_id"])
        except sqlite3.Error:
            pass
    schedule_map.update({k: v for k, v in (context.get("schedule") or {}).items() if v})
    fixtures = []
    if os.path.exists(archive):
        with open(archive, newline="", encoding="utf-8") as handle:
            for row in _csv.DictReader(handle):
                biz = row.get("business_date") or business_day(
                    row.get("kickoff") or "", row.get("match_date") or "")
                if biz not in wanted_dates:
                    continue
                fixtures.append({
                    "match_date": row.get("match_date"), "match_num": row.get("match_num"),
                    "league": row.get("league"), "home": row.get("home"),
                    "away": row.get("away"), "kickoff": row.get("kickoff"),
                    "business": biz,
                    "half_score": row.get("half_score"),
                    "full_score": (f"{row.get('home_score')}-{row.get('away_score')}"
                                   if row.get("home_score") else ""),
                    "schedule_id": (schedule_map.get(
                        f"{row.get('match_date')}|{row.get('match_num')}")
                        or context.get("schedule", {}).get(
                            f"{row.get('match_date')}|{row.get('match_num')}")),
                })
        fixtures.sort(key=lambda r: (r["business"], r["match_num"]), reverse=True)

    for fixture in fixtures:
        fixture.setdefault("business", business_day(fixture.get("kickoff") or "",
                                                    fixture.get("match_date") or ""))
        if not fixture.get("business"):
            fixture["business"] = business_day(fixture.get("kickoff") or "",
                                               fixture.get("match_date") or "")
    # 只保留业务日落在窗口内的（竞彩的卡会踢到次日凌晨）
    fixtures = [f for f in fixtures if f.get("business") in wanted_dates]
    fixtures = fixtures[: args.limit]

    table_cache = load_tables()
    bundle = {}
    fixture_schedule: dict[str, str] = {}
    titan_cache: dict[str, list[dict]] = {}
    five_cache: dict[str, tuple[dict, dict]] = {}

    for fixture in fixtures:
        day_text = fixture["match_date"]
        try:
            day = date.fromisoformat(day_text)
        except (TypeError, ValueError):
            continue
        # 500.com 按销售日归档，所以比赛日当天找不到时往前一天找
        raw_fixtures, raw_detail, upstream = {}, {}, {}
        for lookback in (0, 1, 2):
            key_day = (day - timedelta(days=lookback)).isoformat()
            if key_day not in five_cache:
                five_cache[key_day] = five_day(day - timedelta(days=lookback))
            candidate_fixtures, candidate_detail = five_cache[key_day]
            candidate = candidate_fixtures.get(fixture["match_num"]) or {}
            if candidate and (candidate.get("homename") in (None, fixture["home"])
                              or candidate.get("awayname") in (None, fixture["away"])
                              or True):
                raw_fixtures, raw_detail, upstream = (candidate_fixtures,
                                                      candidate_detail, candidate)
                break
        detail = raw_detail.get(upstream.get("id") or "") or {}

        companies: list[dict] = []
        schedule_id = fixture.get("schedule_id")
        if schedule_id:
            fixture_schedule[f"{day_text}|{fixture['match_num']}"] = str(schedule_id)
        if schedule_id:
            if schedule_id not in titan_cache:
                blob = fetch(TITAN.format(id=schedule_id), HEADERS_TITAN)
                titan_cache[schedule_id] = pick_mainstream(
                    parse_titan(blob.decode("utf-8", "replace"))) if blob else []
            companies = titan_cache[schedule_id]

        key = f"{day_text}|{fixture['match_num']}"
        bundle[key] = {
            "date": day_text,
            "business": fixture.get("business") or business_day(
                fixture.get("kickoff") or "", day_text),
            "num": fixture["match_num"],
            "league": fixture["league"] or upstream.get("league") or "",
            "home": fixture["home"],
            "away": fixture["away"],
            "kickoff": fixture["kickoff"] or "",
            "score": fixture["full_score"] or "",
            "half": fixture["half_score"] or "",
            "europe": europe_rows(detail),
            "companies": companies,
            "asian": asian_rows(detail),
            "overunder": overunder_rows(detail),
            "form_home": form(connection, fixture["home"], day_text) if has_db
                         else context.get("form", {}).get(fixture["home"], []),
            "form_away": form(connection, fixture["away"], day_text) if has_db
                         else context.get("form", {}).get(fixture["away"], []),
            "h2h": head_to_head(connection, fixture["home"], fixture["away"], day_text) if has_db
                   else context.get("h2h", {}).get(f"{fixture['home']}|{fixture['away']}"),
            "injuries_home": injuries(connection, fixture["home"]) if has_db
                             else context.get("injuries", {}).get(fixture["home"], []),
            "injuries_away": injuries(connection, fixture["away"]) if has_db
                             else context.get("injuries", {}).get(fixture["away"], []),
        }
        official = official_table(table_cache, bundle[key]["league"])
        if official:
            lookup = {row["team"]: row for row in official if row.get("team")}
            home_row, away_row = lookup.get(fixture["home"]), lookup.get(fixture["away"])
            if home_row or away_row:
                bundle[key]["official_standings"] = {
                    "league": bundle[key]["league"],
                    "season": (table_cache.get(bundle[key]["league"]) or {}).get("season_id"),
                    "size": len(official),
                    "home": home_row,
                    "away": away_row,
                }

        table = standings(connection, bundle[key]["league"]) if has_db else []
        if not has_db:
            table = context.get("standings", {}).get(bundle[key]["league"], [])
        if table:
            lookup = {row["team"]: row for row in table}
            bundle[key]["standings"] = {
                "home": lookup.get(fixture["home"]),
                "away": lookup.get(fixture["away"]),
                "size": len(table),
            }

    os.makedirs(OUT_DIR, exist_ok=True)
    with open(TABLES_FILE, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(table_cache, handle, ensure_ascii=False, separators=(",", ":"))
    with open(OUT_FILE, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(bundle, handle, ensure_ascii=False, separators=(",", ":"))
    if has_db:
        teams = {v for item in bundle.values() for v in (item["home"], item["away"])}
        leagues = {item["league"] for item in bundle.values() if item["league"]}
        context = {
            "form": {team: form(connection, team, max(wanted_dates)) for team in teams},
            "h2h": {f"{item['home']}|{item['away']}": item["h2h"]
                    for item in bundle.values()},
            "injuries": {team: injuries(connection, team) for team in teams},
            "standings": {league: standings(connection, league) for league in leagues},
            "schedule": dict(fixture_schedule),
        }
        with open(CONTEXT_FILE, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(context, handle, ensure_ascii=False, separators=(",", ":"))

    filled = sum(1 for v in bundle.values() if v["companies"])
    asian = sum(1 for v in bundle.values() if v["asian"])
    print(f"written {os.path.relpath(OUT_FILE, REPO_ROOT)}  {len(bundle)} 场  "
          f"欧指 {filled} 家数据齐全 亚指 {asian} 场  {round(os.path.getsize(OUT_FILE) / 1024)} KB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
