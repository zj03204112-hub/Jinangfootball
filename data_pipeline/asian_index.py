#!/usr/bin/env python3
"""Read the two market signals that the jingcai prices do not carry.

Jingcai publishes one number per outcome. The bookmakers publish more: a European price set from
which the margin can be stripped, and an Asian line whose two water levels say how the money is
split after the margin comes out. Those are independent of the jingcai feed and often disagree
with it, which is the whole point of looking.

What this module computes for one fixture:

    欧指共识    de-vig each bookmaker's 1X2 with the power method, then average the probabilities
    亚盘去水    strip the water margin from both sides of the Asian line to get a home-cover
               probability, per bookmaker, together with the numeric line
    盘口分歧    the spread of that probability across bookmakers and the spread of the line
    矛盾        whether the Asian money points the opposite way to the European consensus

The water levels are Hong Kong style: a home bet at 0.88 returns 0.88 profit per unit, so the
implied probability before de-vigging is 1/(1+0.88). Summing both sides gives the bookmaker's
margin, which is then removed proportionally.

Usage:
    python data_pipeline/asian_index.py --date 2026-12-09
"""

from __future__ import annotations

import argparse
import os
import re
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from devig import power_devig  # noqa: E402

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(REPO_ROOT, "football_model_database.sqlite")

# 亚盘让球数的中文写法 → 数值
NUMBERS = {"平手": 0.0, "半球": 0.5, "一球": 1.0, "球半": 1.5, "两球": 2.0, "两球半": 2.5,
           "三球": 3.0, "三球半": 3.5, "四球": 4.0, "四球半": 4.5, "五球": 5.0}
FRACTIONS = {"半球": 0.5, "球半": 1.5, "两球半": 2.5, "三球半": 3.5, "平手": 0.0}


def parse_line(text: str) -> float | None:
    """'两球/两球半' is a split line, reported as its midpoint 2.25; '受半球' is negative."""
    if not text:
        return None
    raw = text.strip()
    sign = -1.0 if raw.startswith("受") else 1.0
    if sign < 0:
        raw = raw[1:]
    raw = raw.replace("受", "")
    if "/" in raw:
        left, right = raw.split("/", 1)
        a, b = parse_line(left), parse_line(right)
        if a is None or b is None:
            return None
        return sign * (a + b) / 2
    if raw in NUMBERS:
        return sign * NUMBERS[raw]
    match = re.fullmatch(r"([一二三四五])球(半?)", raw)
    if match:
        base = {"一": 1.0, "二": 2.0, "三": 3.0, "四": 4.0, "五": 5.0}[match.group(1)]
        return sign * (base + (0.5 if match.group(2) else 0.0))
    return None


def devig_water(home_water: str, away_water: str) -> float | None:
    """Strip the margin from a Hong Kong style pair of water levels."""
    try:
        home, away = float(home_water), float(away_water)
    except (TypeError, ValueError):
        return None
    if home <= 0 or away <= 0:
        return None
    implied_home, implied_away = 1.0 / (1.0 + home), 1.0 / (1.0 + away)
    total = implied_home + implied_away
    return implied_home / total if total else None


def europe_consensus(sets: dict[str, str]) -> dict | None:
    """Average the de-vigged 1X2 of every bookmaker in the node, skipping the average itself."""
    rows = []
    for key, value in sets.items():
        if key == "avg":
            continue
        parts = [p for p in str(value).split(",") if p]
        if len(parts) != 3:
            continue
        try:
            odds = [float(p) for p in parts]
        except ValueError:
            continue
        probs = power_devig(odds)
        if probs:
            rows.append(probs)
    if not rows:
        return None
    count = len(rows)
    return {"n": count,
            "home": sum(r[0] for r in rows) / count,
            "draw": sum(r[1] for r in rows) / count,
            "away": sum(r[2] for r in rows) / count}


def asian_index(sets: dict[str, str]) -> dict | None:
    """Per bookmaker: the line, the de-vigged home-cover probability, and the gap between them."""
    books = []
    for key, value in sets.items():
        parts = [p for p in str(value).split(",") if p]
        if len(parts) != 3:
            continue
        line = parse_line(parts[1])
        cover = devig_water(parts[0], parts[2])
        if line is None or cover is None:
            continue
        books.append({"book": key, "line": line, "cover": cover,
                      "water_home": parts[0], "water_away": parts[2]})
    if not books:
        return None
    covers = [b["cover"] for b in books]
    lines = [b["line"] for b in books]
    return {"books": books,
            "cover": sum(covers) / len(covers),
            "cover_spread": max(covers) - min(covers),
            "line": sum(lines) / len(lines),
            "line_spread": max(lines) - min(lines)}



def implied_lambdas(consensus: dict) -> tuple[float, float] | None:
    """Fit a Poisson pair to the de-vigged 1X2, so the European view can be expressed in goals."""
    import research_poisson as poisson

    target = (consensus["home"], consensus["draw"], consensus["away"])
    best, best_error = None, 1e9
    for home in [0.4 + 0.1 * i for i in range(36)]:
        for away in [0.3 + 0.1 * j for j in range(36)]:
            probs, _ = poisson.outcomes(poisson.score_matrix(home, away), 0.0)
            error = sum((probs[k] - target[k]) ** 2 for k in range(3))
            if error < best_error:
                best, best_error = (home, away), error
    return best


def fair_line(lambdas: tuple[float, float]) -> float | None:
    """The handicap at which the goal-difference distribution is balanced."""
    import research_poisson as poisson

    home, away = lambdas
    matrix = poisson.score_matrix(home, away)
    size = len(matrix)
    diff_prob: dict[int, float] = {}
    for i in range(size):
        for j in range(size):
            diff_prob[i - j] = diff_prob.get(i - j, 0.0) + matrix[i][j]
    best, best_error = 0.0, 1e9
    step = -5.0
    while step <= 5.0:
        # 半盘口没有走盘：主队赢盘概率 = P(净胜 > 线)
        cover = sum(p for d, p in diff_prob.items() if d > step)
        error = abs(cover - 0.5)
        if error < best_error:
            best, best_error = step, error
        step += 0.25
    return best


def report(date_text: str) -> None:
    import build_match_detail as detail

    from datetime import date

    day = date.fromisoformat(date_text)
    fixtures, odds = detail.five_day(day)
    if not fixtures:
        print(f"{date_text}: 500 档案取不到")
        return

    connection = sqlite3.connect(DB)
    connection.row_factory = sqlite3.Row
    results = {}
    for row in connection.execute(
            """SELECT matchnum, home_score, away_score, result_spf, result_hhad, match_date
               FROM jc_history WHERE match_date IN (?, ?)""",
            (date_text, (day + __import__("datetime").timedelta(days=1)).isoformat())):
        results[row["matchnum"]] = dict(row)

    print(f"{date_text}  共 {len(fixtures)} 场\n")
    for number, fixture in sorted(fixtures.items()):
        entry = odds.get(fixture.get("id") or "") or {}
        consensus = europe_consensus(entry.get("europe") or {})
        asian = asian_index(entry.get("asian") or {})
        if not consensus or not asian:
            continue
        result = results.get(number) or {}
        lambdas = implied_lambdas(consensus)
        fair = fair_line(lambdas) if lambdas else None
        gap = (asian["line"] - fair) if fair is not None else None
        verdict = "两者一致"
        if gap is not None and gap >= 0.25:
            verdict = f"亚盘比欧指多让 {gap:.2f} 球（亚盘更看好主队）"
        elif gap is not None and gap <= -0.25:
            verdict = f"亚盘比欧指少让 {abs(gap):.2f} 球（亚盘更看好客队）"
        print(f"{number} {fixture.get('homename')} - {fixture.get('awayname')}")
        print(f"   欧指共识（{consensus['n']} 家）  主 {consensus['home'] * 100:.0f}% / "
              f"平 {consensus['draw'] * 100:.0f}% / 客 {consensus['away'] * 100:.0f}%")
        print(f"   亚盘去水           盘口 {asian['line']:+.2f}"
              f"（各家差 {asian['line_spread']:.2f}）"
              f"  主队赢盘 {asian['cover'] * 100:.0f}%"
              f"（各家差 {asian['cover_spread'] * 100:.0f}pp）")
        expected = f"  λ≈{lambdas[0]:.2f}/{lambdas[1]:.2f}" if lambdas else ""
        fair_text = f"欧指隐含让球 {fair:+.2f}" if fair is not None else "欧指隐含让球 —"
        print(f"   换算              {fair_text}{expected}")
        print(f"   对比              {verdict}")
        if result:
            print(f"   实际              {result.get('home_score')}:{result.get('away_score')}  "
                  f"{result.get('result_spf')} / {result.get('result_hhad')}")
        print()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", default="", help="match day, e.g. 2026-12-09")
    args = parser.parse_args()
    if not args.date:
        print("需要 --date")
        return 1
    report(args.date)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
