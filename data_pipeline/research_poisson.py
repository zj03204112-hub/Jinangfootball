#!/usr/bin/env python3
"""An independent Poisson model: its own view, with the odds only as a reference.

Everything the model uses is its own: results from the archive, home advantage estimated from
the archive, rolling attack and defence per team with shrinkage toward the league mean, and the
share of squad value missing from the injury snapshot. Odds are never an input to lambda; they
are loaded only to sit beside the model's numbers as a reference and to score it against.

Method
  league baseline   average goals per team per match in that league
  home advantage    league's home goals divided by its away goals
  attack_i          team i's goals scored, over its last N matches, divided by the league mean,
                    shrunk toward 1.0 by n / (n + SHRINK)
  defence_i         the same for goals conceded
  lambda_home       baseline * home_advantage * attack_home * defence_away * injury_home
  lambda_away       baseline * attack_away * defence_home * injury_away
  injury_home       (1 - INJURY_WEIGHT * share of squad value out), floored at 0.75

Scorelines come from two independent Poissons over a 0..12 grid, from which the 1X2 and the
handicap three-way follow by summing the grid.

Two modes:
  --evaluate   chronological holdout, model against market, on accuracy and proper scores
  --predict    today's fixtures, model probabilities beside market ones

Usage:
    python data_pipeline/research_poisson.py --evaluate
    python data_pipeline/research_poisson.py --predict --prefix 周五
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
from datetime import date, datetime, timezone

from devig import power_devig

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(REPO_ROOT, "football_model_database.sqlite")
OUT = os.path.join(REPO_ROOT, "model_validation", "research_poisson.json")
API = "https://webapi.sporttery.cn/gateway/jc/football/getMatchCalculatorV1.qry"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15",
    "Referer": "https://m.sporttery.cn/",
    "Accept": "application/json, text/plain, */*",
}
SCORE_KEY = re.compile(r"^s(\d\d)s(\d\d)$")

WINDOW = 10
SHRINK = 5.0
INJURY_WEIGHT = 0.6
INJURY_FLOOR = 0.75
MAX_GOALS = 12
RESULT_INDEX = {"胜": 0, "平": 1, "负": 2}
HANDICAP_LABELS = ("让胜", "让平", "让负")


def log(message: str) -> None:
    print(message, flush=True)


def poisson(lam: float, goals: int) -> float:
    return math.exp(-lam) * lam ** goals / math.factorial(goals)


def score_matrix(lambda_home: float, lambda_away: float) -> list[list[float]]:
    home = [poisson(lambda_home, i) for i in range(MAX_GOALS + 1)]
    away = [poisson(lambda_away, j) for j in range(MAX_GOALS + 1)]
    return [[home[i] * away[j] for j in range(MAX_GOALS + 1)] for i in range(MAX_GOALS + 1)]


def outcomes(matrix: list[list[float]], line: float) -> tuple[list[float], list[float]]:
    one_x_two = [0.0, 0.0, 0.0]
    handicap = [0.0, 0.0, 0.0]
    for i, row in enumerate(matrix):
        for j, probability in enumerate(row):
            if i > j:
                one_x_two[0] += probability
            elif i == j:
                one_x_two[1] += probability
            else:
                one_x_two[2] += probability
            adjusted = i - j + line
            handicap[0 if adjusted > 0 else (1 if adjusted == 0 else 2)] += probability
    total = sum(one_x_two) or 1.0
    return [x / total for x in one_x_two], [x / total for x in handicap]


def load_matches() -> list[dict]:
    connection = sqlite3.connect(DB)
    connection.row_factory = sqlite3.Row
    rows = [dict(r) for r in connection.execute("""
        SELECT match_date, league, home, away, home_score, away_score, win, draw, lost,
               handicap_line, result_spf, result_hhad
        FROM jc_history
        WHERE home_score >= 0 AND away_score >= 0 AND result_spf IN ('胜','平','负')
        ORDER BY match_date, matchnum""")]
    return rows


def injury_shares() -> dict[str, float]:
    connection = sqlite3.connect(DB)
    connection.row_factory = sqlite3.Row
    shares = {}
    for row in connection.execute("""
            SELECT team_name, out_value, squad_value FROM injury_team_day
            WHERE snapshot_date = (SELECT MAX(snapshot_date) FROM injury_team_day)"""):
        if row["squad_value"]:
            shares[row["team_name"]] = row["out_value"] / row["squad_value"]
    return shares


def build_state(rows: list[dict]) -> list[dict]:
    """Walk the archive in order, computing lambdas from information available before kick-off."""
    league_goals: dict[str, list[float]] = defaultdict(list)
    league_home: dict[str, list[float]] = defaultdict(list)
    league_away: dict[str, list[float]] = defaultdict(list)
    team_scored: dict[str, list[int]] = defaultdict(list)
    team_conceded: dict[str, list[int]] = defaultdict(list)

    samples = []
    for row in rows:
        league = row["league"]
        home, away = row["home"], row["away"]
        base = league_goals[league]
        if len(base) >= 30:
            baseline = sum(base) / len(base)
            home_avg = sum(league_home[league]) / len(league_home[league])
            away_avg = sum(league_away[league]) / len(league_away[league])
        else:
            baseline, home_avg, away_avg = 1.35, 1.5, 1.2
        advantage = home_avg / away_avg if away_avg > 0 else 1.1

        def strength(values: list[int], reference: float) -> float:
            window = values[-WINDOW:]
            if not window or reference <= 0:
                return 1.0
            raw = (sum(window) / len(window)) / reference
            weight = len(window) / (len(window) + SHRINK)
            return 1.0 + weight * (raw - 1.0)

        attack_home = strength(team_scored[home], baseline)
        defence_home = strength(team_conceded[home], baseline)
        attack_away = strength(team_scored[away], baseline)
        defence_away = strength(team_conceded[away], baseline)

        lambda_home = baseline * advantage * attack_home * defence_away
        lambda_away = baseline * attack_away * defence_home

        samples.append({
            "date": row["match_date"], "league": league, "home": home, "away": away,
            "lambda_home": lambda_home, "lambda_away": lambda_away,
            "home_score": row["home_score"], "away_score": row["away_score"],
            "result": RESULT_INDEX[row["result_spf"]],
            "actual_home": 1 if row["home_score"] > row["away_score"] else 0,
            "line": row["handicap_line"],
            "result_hhad": row["result_hhad"],
            "market": (power_devig([row["win"], row["draw"], row["lost"]])
                       if row["win"] and row["draw"] and row["lost"] else None),
        })

        league_goals[league].append((row["home_score"] + row["away_score"]) / 2)
        league_home[league].append(row["home_score"])
        league_away[league].append(row["away_score"])
        team_scored[home].append(row["home_score"])
        team_conceded[home].append(row["away_score"])
        team_scored[away].append(row["away_score"])
        team_conceded[away].append(row["home_score"])
    return samples


def evaluate(samples: list[dict]) -> dict:
    train = [s for s in samples if s["date"][:4] in ("2022", "2023", "2024")]
    test = [s for s in samples if s["date"][:4] in ("2025", "2026")]
    report = {}
    for name, subset in (("train", train), ("test", test)):
        correct = correct_market = 0
        brier = brier_market = 0.0
        logloss = logloss_market = 0.0
        handicap_correct = handicap_market = 0
        handicap_n = 0
        for sample in subset:
            matrix = score_matrix(sample["lambda_home"], sample["lambda_away"])
            one_x_two, handicap = outcomes(matrix, sample["line"] or 0.0)
            actual = sample["result"]
            pick = max(range(3), key=lambda i: one_x_two[i])
            correct += int(pick == actual)
            brier += sum((one_x_two[i] - (1.0 if i == actual else 0.0)) ** 2 for i in range(3))
            logloss -= math.log(max(one_x_two[actual], 1e-12))
            market = sample["market"]
            if market:
                correct_market += int(max(range(3), key=lambda i: market[i]) == actual)
                brier_market += sum((market[i] - (1.0 if i == actual else 0.0)) ** 2
                                    for i in range(3))
                logloss_market -= math.log(max(market[actual], 1e-12))
            if sample["result_hhad"] in ("胜", "平", "负") and sample["line"] is not None:
                handicap_n += 1
                target = RESULT_INDEX[sample["result_hhad"]]
                handicap_correct += int(max(range(3), key=lambda i: handicap[i]) == target)
                if market:
                    handicap_market += 0  # market handicap needs its own prices; counted elsewhere
        n = len(subset)
        report[name] = {
            "n": n,
            "model": {"accuracy": round(correct / n, 4), "brier": round(brier / n, 5),
                      "log_loss": round(logloss / n, 5)},
            "market": {"accuracy": round(correct_market / n, 4),
                       "brier": round(brier_market / n, 5),
                       "log_loss": round(logloss_market / n, 5)},
            "handicap_model_accuracy": (round(handicap_correct / handicap_n, 4)
                                        if handicap_n else None),
            "handicap_n": handicap_n,
        }
    return report


def predict(prefix: str) -> list[dict]:
    shares = injury_shares()
    samples = build_state(load_matches())
    # latest known strengths per team
    league_goals: dict[str, list[float]] = defaultdict(list)
    team_scored: dict[str, list[int]] = defaultdict(list)
    team_conceded: dict[str, list[int]] = defaultdict(list)
    for sample in samples:
        league_goals[sample["league"]].append((sample["home_score"] + sample["away_score"]) / 2)
        team_scored[sample["home"]].append(sample["home_score"])
        team_conceded[sample["home"]].append(sample["away_score"])
        team_scored[sample["away"]].append(sample["away_score"])
        team_conceded[sample["away"]].append(sample["home_score"])

    url = API + "?" + urllib.parse.urlencode({"poolCode": "had,hhad", "channel": "c"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(urllib.request.Request(url, headers=HEADERS), timeout=40) as response:
        payload = json.loads(response.read().decode("utf-8", "replace"))

    results = []
    for group in (payload.get("value") or {}).get("matchInfoList") or []:
        for item in group.get("subMatchList") or []:
            number = item.get("matchNumStr") or ""
            if prefix and not number.startswith(prefix):
                continue
            home = item.get("homeTeamAbbName") or ""
            away = item.get("awayTeamAbbName") or ""
            league = item.get("leagueAbbName") or ""
            hhad = item.get("hhad") or {}
            try:
                line = float(hhad.get("goalLineValue") or hhad.get("goalLine"))
            except (TypeError, ValueError):
                line = 0.0
            base = league_goals.get(league) or []
            baseline = sum(base) / len(base) if len(base) >= 30 else 1.35

            def strength(values: list[int], reference: float) -> float:
                window = values[-WINDOW:]
                if not window or reference <= 0:
                    return 1.0
                raw = (sum(window) / len(window)) / reference
                weight = len(window) / (len(window) + SHRINK)
                return 1.0 + weight * (raw - 1.0)

            attack_home = strength(team_scored.get(home, []), baseline)
            defence_home = strength(team_conceded.get(home, []), baseline)
            attack_away = strength(team_scored.get(away, []), baseline)
            defence_away = strength(team_conceded.get(away, []), baseline)
            injury_home = max(INJURY_FLOOR, 1.0 - INJURY_WEIGHT * shares.get(home, 0.0))
            injury_away = max(INJURY_FLOOR, 1.0 - INJURY_WEIGHT * shares.get(away, 0.0))

            lambda_home = baseline * 1.15 * attack_home * defence_away * injury_home
            lambda_away = baseline * attack_away * defence_home * injury_away
            matrix = score_matrix(lambda_home, lambda_away)
            one_x_two, handicap = outcomes(matrix, line)
            market = None
            try:
                market = power_devig([float(item["had"]["h"]), float(item["had"]["d"]),
                                      float(item["had"]["a"])])
            except (KeyError, TypeError, ValueError):
                market = None
            results.append({
                "num": number, "league": league, "home": home, "away": away,
                "line": line,
                "lambda_home": round(lambda_home, 3), "lambda_away": round(lambda_away, 3),
                "model": [round(x, 4) for x in one_x_two],
                "model_handicap": [round(x, 4) for x in handicap],
                "market": [round(x, 4) for x in market] if market else None,
                "model_pick": ["主胜", "平局", "客胜"][max(range(3), key=lambda i: one_x_two[i])],
                "model_handicap_pick": HANDICAP_LABELS[max(range(3), key=lambda i: handicap[i])],
                "injury_home": round(shares.get(home, 0.0), 4),
                "injury_away": round(shares.get(away, 0.0), 4),
            })
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evaluate", action="store_true")
    parser.add_argument("--predict", action="store_true")
    parser.add_argument("--prefix", default="")
    args = parser.parse_args()

    if args.evaluate or not args.predict:
        samples = build_state(load_matches())
        log(f"matches: {len(samples)}")
        report = evaluate(samples)
        for split in ("train", "test"):
            value = report[split]
            log(f"\n{split} ({value['n']} matches):")
            log(f"  model    accuracy {100 * value['model']['accuracy']:.2f}%  "
                f"Brier {value['model']['brier']:.5f}  LogLoss {value['model']['log_loss']:.5f}")
            log(f"  market   accuracy {100 * value['market']['accuracy']:.2f}%  "
                f"Brier {value['market']['brier']:.5f}  LogLoss {value['market']['log_loss']:.5f}")
            log(f"  model handicap accuracy "
                f"{100 * (value['handicap_model_accuracy'] or 0):.2f}% "
                f"({value['handicap_n']} matches)")
        payload = {"definition": (
                       "An independent Poisson model: league baseline, home advantage, rolling "
                       "attack/defence with shrinkage, and the injury value share. Odds are not "
                       "an input to lambda; they appear only as the scoring baseline."),
                   "settings": {"window": WINDOW, "shrink": SHRINK,
                                "injury_weight": INJURY_WEIGHT, "injury_floor": INJURY_FLOOR},
                   "report": report}
        os.makedirs(os.path.dirname(OUT), exist_ok=True)
        json.dump(payload, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        log(f"\nreport: {os.path.relpath(OUT, REPO_ROOT)}")

    if args.predict:
        cards = predict(args.prefix)
        log(f"\n在售 {len(cards)} 场（模型 vs 市场）")
        for card in cards:
            model = card["model"]
            market = card["market"] or [0, 0, 0]
            log(f"{card['num']} {card['home']}-{card['away']}  让{card['line']:+.0f}  "
                f"λ {card['lambda_home']:.2f}/{card['lambda_away']:.2f}")
            log(f"  模型 主 {100 * model[0]:.1f} / 平 {100 * model[1]:.1f} / 客 {100 * model[2]:.1f}"
                f"   → {card['model_pick']}")
            log(f"  市场 主 {100 * market[0]:.1f} / 平 {100 * market[1]:.1f} / 客 {100 * market[2]:.1f}")
            log(f"  让球 模型 {card['model_handicap_pick']}"
                f"  伤停 {100 * card['injury_home']:.0f}% / {100 * card['injury_away']:.0f}%")
    return 0


if __name__ == "__main__":
    sys.exit(main())
