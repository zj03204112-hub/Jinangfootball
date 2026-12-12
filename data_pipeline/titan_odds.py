#!/usr/bin/env python3
"""Every bookmaker's odds for a whole day, from titan007's mobile endpoint.

500.com was the source for the European handicap index and the Asian line, but it puts a bot
challenge on its index page and serves empty tables when it feels like it, which made the daily
prediction unreliable. titan007 answers the same questions better: one request per day returns
every match, every league, and — for each fixture — each bookmaker's opening and current price.

    https://m.titan007.com/GetOddsChangeData.ashx
        ?date=YYYY-MM-DD&companyid=1,3,4,8,9,12,14,17,19&lang=0&type=0&odds=N

    odds=1  欧指让球盘   line, home, away          (a European handicap, three-way)
    odds=2  亚盘         line, home water, away water
    odds=3  欧指 1X2     home, draw, away

The body is three sections separated by "$$":

    0  leagues   id^name^flag!
    1  fixtures  id^league^kickoff^home^away^?^?^?^homeRank^awayRank!
    2  odds      id^company^oddsId^a^b^c^open_a^open_b^open_c!

so the opening price is in the same record as the current one, which is exactly the movement the
protocol needs.

Company ids come from the array in https://m.titan007.com/script/odds.js; titan masks the last
character of each name, so the map below restores what is unambiguous and leaves the rest marked.

Usage:
    python data_pipeline/titan_odds.py --date 2026-12-12 --list
    python data_pipeline/titan_odds.py --date 2026-12-12 --match 大阪钢巴
"""

from __future__ import annotations

import argparse
import gzip
import os
import urllib.error
import urllib.request
from datetime import date as date_type

BASE = "https://m.titan007.com/GetOddsChangeData.ashx"

HEADERS = {
    "User-Agent": ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
                   "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile Safari/604.1"),
    "Accept": "*/*", "Accept-Encoding": "gzip", "Accept-Language": "zh-CN,zh;q=0.9",
    "Referer": "https://m.titan007.com/odds/3073117.htm",
    "X-Requested-With": "XMLHttpRequest",
}

# titan 在公司名里把最后一个字打了码，能确定的补全，其余保留原样
COMPANY_NAMES = {
    "1": "澳门", "3": "皇冠", "4": "立博", "7": "SNAI", "8": "Bet365", "9": "威廉希尔",
    "12": "易胜博", "14": "伟德", "17": "明陞", "18": "EuroBet", "19": "Interwetten",
    "22": "10BET", "23": "金宝博", "24": "12bet", "31": "利记", "33": "永利", "35": "盈禾",
    "48": "香港马会",
}

# 澳门/皇冠/立博/Bet365/威廉希尔/易胜博/伟德/明陞 是亚洲盘的主流报价者
MAINSTREAM = ["1", "3", "4", "8", "9", "12", "14", "17"]

# 三种盘口的字段含义，按实测核对：odds=1 的盘口值与 500 的亚盘收盘一致，
# odds=2 的盘口值是大小球，odds=3 给出三项赔率。
KINDS = {
    1: {"name": "亚盘", "fields": ("line", "home_water", "away_water")},
    2: {"name": "大小球", "fields": ("line", "over", "under")},
    3: {"name": "欧指1X2", "fields": ("home", "draw", "away")},
}

# 记录里三段数字的顺序：先初盘，后即时（用利物浦核对：初 0.75 → 现 0.50，与 500 的 0.67 → 0.50 对应）
OPEN_OFFSET = 3
NOW_OFFSET = 6


def fetch(date: str, odds: int, companies: list[str] | None = None) -> str | None:
    if companies is None:
        companies = MAINSTREAM
    query = (f"{BASE}?date={date}&companyid={','.join(companies)}"
             f"&lang=0&type=0&odds={odds}")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(urllib.request.Request(query, headers=HEADERS), timeout=40) as response:
            raw = response.read()
            if response.headers.get("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError):
        return None
    return raw.decode("utf-8", "replace") or None


def parse(body: str, odds: int) -> dict:
    """Split the three sections and normalise the odds records into named fields."""
    sections = body.split("$$")
    if len(sections) < 3:
        return {"leagues": {}, "matches": {}, "odds": {}}

    leagues = {}
    for chunk in sections[0].split("!"):
        parts = chunk.split("^")
        if len(parts) >= 2 and parts[0]:
            leagues[parts[0]] = parts[1]

    matches = {}
    for chunk in sections[1].split("!"):
        parts = chunk.split("^")
        if len(parts) >= 5 and parts[0]:
            matches[parts[0]] = {
                "id": parts[0], "league_id": parts[1], "kickoff": parts[2],
                "home": parts[3], "away": parts[4],
                "home_rank": parts[8] if len(parts) > 8 else "",
                "away_rank": parts[9] if len(parts) > 9 else "",
            }

    names = KINDS[odds]["fields"]
    records: dict[str, list[dict]] = {}
    for chunk in sections[2].split("!"):
        parts = chunk.split("^")
        if len(parts) < 9 or not parts[0]:
            continue
        entry = {"company": parts[1], "company_name": COMPANY_NAMES.get(parts[1], parts[1]),
                 "odds_id": parts[2]}
        for index, name in enumerate(names):
            entry[name] = parts[NOW_OFFSET + index]
            entry["open_" + name] = parts[OPEN_OFFSET + index]
        records.setdefault(parts[0], []).append(entry)
    return {"leagues": leagues, "matches": matches, "odds": records}


def day(date: str, odds: int = 2, companies: list[str] | None = None) -> dict:
    body = fetch(date, odds, companies)
    if not body:
        return {"leagues": {}, "matches": {}, "odds": {}}
    return parse(body, odds)


def number(text: str) -> float | None:
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def asian_summary(records: list[dict]) -> dict | None:
    """Average the opening and current Asian line and water across bookmakers."""
    lines_open, lines_now, water_open, water_now = [], [], [], []
    for record in records:
        line_open = number(record.get("open_line"))
        line_now = number(record.get("line"))
        home_open = number(record.get("open_home_water"))
        home_now = number(record.get("home_water"))
        if line_open is not None:
            lines_open.append(line_open)
        if line_now is not None:
            lines_now.append(line_now)
        if home_open is not None:
            water_open.append(home_open)
        if home_now is not None:
            water_now.append(home_now)
    if not lines_now:
        return None
    average = lambda xs: sum(xs) / len(xs) if xs else None
    return {
        "books": len(records),
        "line_open": average(lines_open), "line_now": average(lines_now),
        "rise": (average(lines_now) - average(lines_open)) if lines_open else None,
        "water_open": average(water_open), "water_now": average(water_now),
        "water_rise": ((average(water_now) - average(water_open))
                       if water_open and water_now else None),
    }


def european_handicap_summary(records: list[dict]) -> dict | None:
    """The European handicap: how often the home side is priced to cover, averaged."""
    covers = []
    for record in records:
        home = number(record.get("home"))
        away = number(record.get("away"))
        if home and away and home > 1 and away > 1:
            implied_home = 1 / home
            covers.append(implied_home / (implied_home + 1 / away))
    if not covers:
        return None
    return {"books": len(covers), "home_cover": sum(covers) / len(covers),
            "lines": sorted({number(r.get("line")) for r in records
                             if number(r.get("line")) is not None})}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", default=date_type.today().isoformat())
    parser.add_argument("--odds", type=int, default=2, choices=[1, 2, 3])
    parser.add_argument("--list", action="store_true", help="fixture list only")
    parser.add_argument("--match", help="part of a team name")
    args = parser.parse_args()

    data = day(args.date, args.odds)
    if not data["matches"]:
        print("取不到数据")
        return 1
    print(f"{args.date}  {KINDS[args.odds]['name']}  "
          f"{len(data['matches'])} 场 / {len(data['leagues'])} 联赛")

    if args.match:
        for match_id, match in data["matches"].items():
            if args.match not in match["home"] + match["away"]:
                continue
            league = data["leagues"].get(match["league_id"], "")
            print(f"\n{match['home']} vs {match['away']}   {league}   "
                  f"{match['kickoff'][:8]} {match['kickoff'][8:12]}:{match['kickoff'][12:14]}")
            for record in sorted(data["odds"].get(match_id, []),
                                 key=lambda r: int(r["company"]) if r["company"].isdigit() else 99):
                print(f"  {record['company_name']:>11s}  初 "
                      + " / ".join(record.get("open_" + f, "-") for f in KINDS[args.odds]["fields"])
                      + "   →   现 "
                      + " / ".join(record.get(f, "-") for f in KINDS[args.odds]["fields"]))
            if args.odds == 2:
                summary = asian_summary(data["odds"].get(match_id, []))
                if summary:
                    print(f"  → 亚盘 {summary['books']} 家  初 {summary['line_open']:+.2f} → "
                          f"现 {summary['line_now']:+.2f}（{summary['rise']:+.2f}）  "
                          f"主水 {summary['water_open']:.2f} → {summary['water_now']:.2f}"
                          f"（{summary['water_rise']:+.2f}）")
        return 0

    if args.list:
        for match_id, match in sorted(data["matches"].items(),
                                      key=lambda kv: kv[1]["kickoff"]):
            league = data["leagues"].get(match["league_id"], "")
            print(f"{match['kickoff'][8:12]}  {league[:8]:8s} {match['home'][:12]}-"
                  f"{match['away'][:12]}  ({len(data['odds'].get(match_id, []))} 家)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
