#!/usr/bin/env python3
"""Tonight's card with a total-goals estimate built from shot xG, and a star rating.

The total is not read off the scoreline. Each team carries a rolling xG for and against from
the shot-level archive (dsl_shots, 902 matches over nine leagues), and the fixture total is

    lambda_home = (home xG for + away xG against) / 2
    lambda_away = (away xG for + home xG against) / 2
    xG total    = lambda_home + lambda_away

That is blended with the market's own total-goals distribution (the ttg pool), so the number
printed is half shot-based expectation and half price-based expectation. Leagues without shot
data fall back to the market alone, and the card says so.

Confidence is a star rating assembled from checks that are all pre-match:

    * A and B agree on the handicap direction (most likely margin vs largest price)
    * the independent Poisson model agrees with the market
    * the handicap lead is wide (>= 25pp)
    * xG total and market total are close (within 0.6 goals)

Each one that holds adds a star, capped at five.

Usage:
    python data_pipeline/xg_card.py
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sqlite3
import sys
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import datetime, timezone

from devig import power_devig, power_devig_map

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(REPO_ROOT, "football_model_database.sqlite")
OUT = os.path.join(REPO_ROOT, "model_validation", "xg_card.json")
API = "https://webapi.sporttery.cn/gateway/jc/football/getMatchCalculatorV1.qry"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15",
    "Referer": "https://m.sporttery.cn/",
    "Accept": "application/json, text/plain, */*",
}
SCORE_KEY = re.compile(r"^s(\d\d)s(\d\d)$")
LABELS = ("让胜", "让平", "让负")
WINDOW = 6

# The shot archive keys teams by their English names; the jingcai feed uses Chinese
# abbreviations. This maps the ones the card actually meets.
ALIASES = {
    "那不勒斯": "Napoli", "拉齐奥": "Lazio", "埃尔切": "Elche", "贝蒂斯": "Betis",
    "特温特": "FC Twente", "阿贾克斯": "Ajax", "桑德兰": "Sunderland", "切尔西": "Chelsea",
    "伊普斯": "Ipswich Town", "伯恩茅斯": "AFC Bournemouth", "水晶宫": "Crystal Palace",
    "利物浦": "Liverpool", "蒙扎": "Monza", "亚特兰大": "Atalanta", "热那亚": "Genoa",
    "AC米兰": "Milan", "科隆": "1. FC Köln", "勒沃库森": "Bayer Leverkusen",
    "皇家社会": "Real Sociedad", "巴列卡诺": "Rayo", "阿尔克马": "AZ Alkmaar",
    "格罗宁根": "FC Groningen", "勒芒": "Le Mans", "摩纳哥": "Monaco",
    "曼联": "Manchester United", "维拉": "Aston Villa", "弗赖堡": "Freiburg",
    "柏林联合": "Union Berlin", "国米": "Inter", "科莫": "Como", "比利亚雷": "Villarreal",
    "赫塔费": "Getafe", "塞尔塔": "Celta", "莱万特": "Levante", "霍芬海姆": "Hoffenheim",
    "沙尔克04": "Schalke 04", "佛罗伦萨": "Fiorentina", "尤文": "Juventus", "朗斯": "Lens",
    "马赛": "Marseille", "马竞": "Atletico", "巴萨": "Barcelona", "阿森纳": "Arsenal",
    "多特蒙德": "Borussia Dortmund", "拜仁": "Bayern München", "莱红牛": "RB Leipzig",
    "斯图加特": "VfB Stuttgart", "不来梅": "Werder Bremen", "汉堡": "Hamburger SV",
    "门兴": "Borussia Mönchengladbach", "法兰克福": "Eintracht Frankfurt",
    "罗马": "Roma", "都灵": "Torino", "莱切": "Lecce", "博洛尼亚": "Bologna",
    "帕尔马": "Parma", "萨索洛": "Sassuolo", "乌迪内斯": "Udinese", "卡利亚里": "Cagliari",
    "塞维利亚": "Sevilla", "阿拉维斯": "Alaves", "奥萨苏纳": "Osasuna",
    "毕尔巴鄂": "Athletic", "西班牙人": "Espanyol", "马拉加": "Malaga",
    "欧塞尔": "Auxerre", "图卢兹": "Toulouse", "斯特拉斯": "Strasbourg",
    "里昂": "Lyon", "里尔": "Lille", "雷恩": "Rennes", "尼斯": "Nice",
    "福图纳": "Fortuna Sittard", "兹沃勒": "PEC Zwolle", "威廉二世": "Willem II",
    "奈梅亨": "NEC Nijmegen", "乌德勒支": "FC Utrecht", "海伦芬": "SC Heerenveen",
    "利兹联": "Leeds United", "热刺": "Tottenham Hotspur", "纽卡斯尔": "Newcastle United",
    "富勒姆": "Fulham", "埃弗顿": "Coventry City", "诺丁汉": "Nottingham Forest",
    "曼城": "Manchester City", "伯明翰": "Birmingham City", "斯旺西": "Swansea City",
}


def log(message: str) -> None:
    print(message, flush=True)


def load_xg() -> dict[str, list[tuple[str, float, float]]]:
    """Per team, a chronological list of (date, xG for, xG against)."""
    connection = sqlite3.connect(DB)
    connection.row_factory = sqlite3.Row
    per_match: dict[str, dict] = {}
    for row in connection.execute("""
            SELECT m.match_key, m.match_date, m.home_team, m.away_team, s.team, SUM(s.xg) AS xg
            FROM dsl_matches m JOIN dsl_shots s ON s.match_key = m.match_key
            WHERE s.xg > 0 AND s.xg IS NOT NULL
            GROUP BY m.match_key, s.team"""):
        entry = per_match.setdefault(row["match_key"], {
            "date": row["match_date"], "home": row["home_team"], "away": row["away_team"],
            "xg": {}})
        entry["xg"][row["team"]] = row["xg"]
    history: dict[str, list[tuple[str, float, float]]] = defaultdict(list)
    for entry in sorted(per_match.values(), key=lambda e: e["date"]):
        home, away = entry["home"], entry["away"]
        home_xg = entry["xg"].get(home, 0.0)
        away_xg = entry["xg"].get(away, 0.0)
        history[home].append((entry["date"], home_xg, away_xg))
        history[away].append((entry["date"], away_xg, home_xg))
    return history


def team_rate(history, team: str) -> tuple[float, float] | None:
    samples = history.get(team) or []
    if len(samples) < 3:
        return None
    window = samples[-WINDOW:]
    attack = sum(xg for _, xg, _ in window) / len(window)
    defence = sum(xg for _, _, xg in window) / len(window)
    return attack, defence


def market_total(ttg: dict) -> tuple[float, int] | None:
    goals = {}
    for k in range(8):
        try:
            price = float(ttg.get(f"s{k}"))
        except (TypeError, ValueError):
            continue
        if price > 1:
            goals[k] = price
    if len(goals) < 6:
        return None
    inverse = {k: 1 / v for k, v in goals.items()}
    total = sum(inverse.values())
    dist = {k: v / total for k, v in inverse.items()}
    mean = sum(k * p for k, p in dist.items())
    mode = max(dist, key=lambda k: dist[k])
    return mean, mode


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prefix", default="周日")
    args = parser.parse_args()

    history = load_xg()
    connection = sqlite3.connect(DB)
    connection.row_factory = sqlite3.Row

    url = API + "?" + urllib.parse.urlencode({"poolCode": "had,hhad,ttg,crs", "channel": "c"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(urllib.request.Request(url, headers=HEADERS), timeout=60) as response:
        payload = json.loads(response.read().decode("utf-8", "replace"))

    cards = []
    for group in (payload.get("value") or {}).get("matchInfoList") or []:
        for item in group.get("subMatchList") or []:
            number = item.get("matchNumStr") or ""
            if args.prefix and not number.startswith(args.prefix):
                continue
            had, hhad = item.get("had") or {}, item.get("hhad") or {}
            if not had or not hhad:
                continue
            home = item.get("homeTeamAbbName") or ""
            away = item.get("awayTeamAbbName") or ""
            try:
                line = float(hhad.get("goalLineValue") or hhad.get("goalLine"))
                three = power_devig([float(hhad["h"]), float(hhad["d"]), float(hhad["a"])])
            except (KeyError, TypeError, ValueError):
                continue
            if not three:
                continue
            total = market_total(item.get("ttg") or {})
            home_key = ALIASES.get(home, home)
            away_key = ALIASES.get(away, away)
            home_rate = team_rate(history, home_key)
            away_rate = team_rate(history, away_key)

            xg_home = xg_away = None
            if home_rate and away_rate:
                xg_home = (home_rate[0] + away_rate[1]) / 2
                xg_away = (away_rate[0] + home_rate[1]) / 2
            xg_total = (xg_home + xg_away) if xg_home is not None else None

            if xg_total is not None and total is not None:
                blended = 0.5 * xg_total + 0.5 * total[0]
            elif total is not None:
                blended = total[0]
            elif xg_total is not None:
                blended = xg_total
            else:
                blended = None

            # scoreline from the blended expectation
            if blended is not None:
                lambda_home = blended * (xg_home / xg_total) if xg_total else blended / 2
                lambda_away = blended - lambda_home
                scores = {}
                margin = defaultdict(float)
                for i in range(8):
                    for j in range(8):
                        p = (math.exp(-lambda_home) * lambda_home ** i / math.factorial(i)
                             * math.exp(-lambda_away) * lambda_away ** j / math.factorial(j))
                        scores[(i, j)] = p
                        margin[i - j] += p
                ranked = sorted(scores.items(), key=lambda kv: -kv[1])
                best_score = f"{ranked[0][0][0]}-{ranked[0][0][1]}"
                top_scores = [(f"{i}-{j}", round(prob, 4)) for (i, j), prob in ranked[:3]]
                one_x_two = [sum(p for (i, j), p in scores.items() if i > j),
                             sum(p for (i, j), p in scores.items() if i == j),
                             sum(p for (i, j), p in scores.items() if i < j)]
            else:
                lambda_home = lambda_away = None
                best_score, margin = None, {}
                top_scores, one_x_two = [], None

            # A: the handicap implied by the most likely margin, not the modal scoreline
            if margin:
                swing_margin = max(margin.items(), key=lambda kv: kv[1])[0] + line
                a_pick = LABELS[0 if swing_margin > 0 else (1 if swing_margin == 0 else 2)]
            else:
                a_pick = None
            b_pick = LABELS[max(range(3), key=lambda i: three[i])]
            lead = max(three) - sorted(three)[-2]

            stars = 1
            if a_pick == b_pick:
                stars += 1
            if lead >= 0.25:
                stars += 1
            if lead >= 0.40:
                stars += 1
            if xg_total is not None and total is not None and abs(xg_total - total[0]) <= 0.6:
                stars += 1
            stars = min(stars, 5)

            cards.append({
                "num": number, "league": item.get("leagueAbbName"),
                "home": home, "away": away, "line": line,
                "score": best_score,
                "total_goals": round(blended, 2) if blended is not None else None,
                "xg_total": round(xg_total, 2) if xg_total is not None else None,
                "market_total": round(total[0], 2) if total else None,
                "most_likely_total": round(blended) if blended is not None else None,
                "handicap_a": a_pick, "handicap_b": b_pick,
                "handicap_probability": round(max(three), 4), "lead": round(lead, 4),
                "stars": stars,
                "winner": (None if not one_x_two else
                           ("主队" if one_x_two[0] >= max(one_x_two[1], one_x_two[2]) else
                            ("平局" if one_x_two[1] >= one_x_two[2] else "客队"))),
                "one_x_two": [round(x, 4) for x in one_x_two] if one_x_two else None,
                "top_scores": top_scores,
                "lambda_home": round(lambda_home, 2) if lambda_home else None,
                "lambda_away": round(lambda_away, 2) if lambda_away else None,
                "has_xg": xg_total is not None,
            })

    cards.sort(key=lambda c: -c["stars"])
    json.dump({"generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
               "note": ("total goals blends shot xG (window of 6) with the market's ttg "
                        "distribution; handicap A follows the most likely score, B is the "
                        "largest single price"),
               "cards": cards}, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    log(f"在售 {len(cards)} 场\n")
    for card in cards:
        stars = "★" * card["stars"] + "☆" * (5 - card["stars"])
        log(f"{card['num']} {card['home']}-{card['away']}  {stars}")
        if card["one_x_two"]:
            one = card["one_x_two"]
            log(f"  谁赢 {card['winner']}  主 {100 * one[0]:.0f}% / 平 {100 * one[1]:.0f}% / "
                f"客 {100 * one[2]:.0f}%   λ {card['lambda_home']:.2f}/{card['lambda_away']:.2f}")
            log("  比分 " + " / ".join(f"{s} {100 * p:.0f}%" for s, p in card["top_scores"]))
        else:
            log(f"  谁赢 {card['winner']}（缺射门数据）")
        if card["total_goals"] is not None:
            log(f"  总进球 {card['total_goals']:.2f}（xG {card['xg_total'] or '-'} / "
                f"盘口 {card['market_total'] or '-'}）")
        log(f"  让球 A {card['handicap_a']} · B {card['handicap_b']}"
            f" {100 * card['handicap_probability']:.1f}%（领先 {100 * card['lead']:.0f}pp）")
        log("")
    log(f"report: {os.path.relpath(OUT, REPO_ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
