#!/usr/bin/env python3
"""Combine the European consensus with the Asian line and say what both imply.

Two markets view the same fixture differently. The European prices give a probability for each of
the three outcomes; the Asian line gives a handicap and two water levels. Putting them on one scale
means converting both into goals:

    from 欧指   fit a Poisson pair to the de-vigged 1X2, which yields a goal expectation and, from
               the goal-difference distribution, the handicap the Europeans imply
    from 亚盘   strip the water margin to get the market's cover probability at its own line

The interesting case is when the two do not agree. A quarter of a ball or more between the implied
line and the actual line means the Asian money and the European prices disagree, and it is worth
knowing which way before backing either.

Usage:
    python data_pipeline/combine_markets.py --date 2026-12-09
"""

from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import research_poisson as poisson  # noqa: E402
import wu500_asia  # noqa: E402
from asian_index import fair_line, implied_lambdas  # noqa: E402
from devig import power_devig  # noqa: E402

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EURO_CACHE = os.path.join(REPO_ROOT, "model_validation", "tonight_euro.json")


def margin_distribution(lambdas: tuple[float, float]) -> dict[int, float]:
    home, away = lambdas
    matrix = poisson.score_matrix(home, away)
    size = len(matrix)
    dist: dict[int, float] = {}
    for i in range(size):
        for j in range(size):
            dist[i - j] = dist.get(i - j, 0.0) + matrix[i][j]
    total = sum(dist.values())
    return {k: v / total for k, v in dist.items()}


def handicap_three_way(dist: dict[int, float], line: float) -> tuple[float, float, float]:
    """Home covers / push / home fails to cover, against a whole or half line."""
    cover = sum(p for d, p in dist.items() if d > line)
    push = sum(p for d, p in dist.items() if d == line)
    miss = sum(p for d, p in dist.items() if d < line)
    return cover, push, miss


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", default="2026-12-09")
    args = parser.parse_args()

    if not os.path.exists(EURO_CACHE):
        print("先跑 build_match_detail 或今晚的欧指采集")
        return 1
    europe = json.load(open(EURO_CACHE, encoding="utf-8"))

    ids = wu500_asia.fixtures()
    titles = {}
    for fid in ids:
        titles[fid] = wu500_asia.title_of(fid)

    print(f"欧指 {len(europe)} 场 · 500 亚指 {len(ids)} 场\n")

    for number in sorted(europe):
        item = europe[number]
        home, away = item["home"], item["away"]
        consensus = item["cons"]
        if not consensus:
            continue
        p = {"home": consensus[0], "draw": consensus[1], "away": consensus[2]}

        # 找对应的 500 fid：队名常缩写不同（国米/国际米兰），按字重叠匹配
        def overlap(left: str, right: str) -> float:
            a, b = set(left or ""), set(right or "")
            return len(a & b) / len(a | b) if a and b else 0.0

        fid, best = None, 0.0
        for key, title in titles.items():
            if not title:
                continue
            core = title.split("(")[0]
            if "-" in core:
                left, right = core.split("-", 1)
            elif "VS" in core:
                left, right = core.split("VS", 1)
            else:
                continue
            score = (overlap(home, left) + overlap(away, right)) / 2
            if score > best:
                fid, best = key, score
        if best < 0.4:
            fid = None
        asian = wu500_asia.asian_for(fid) if fid else {}

        lambdas = implied_lambdas(p)
        fair = fair_line(lambdas) if lambdas else None
        dist = margin_distribution(lambdas) if lambdas else {}

        print(f"{number} {home} vs {away}")
        print(f"  欧指   主 {p['home']*100:.1f}% / 平 {p['draw']*100:.1f}% / 客 {p['away']*100:.1f}%"
              f"   λ≈{lambdas[0]:.2f}/{lambdas[1]:.2f}" if lambdas else "")
        if fair is not None:
            print(f"  欧指隐含让球 {fair:+.2f}")
        if asian:
            line = asian["line"]
            cover, push, miss = handicap_three_way(dist, line) if dist else (0, 0, 0)
            print(f"  亚盘   {line:+.2f}（各家差 {asian['line_spread']:.2f}）"
                  f"  水位去水后主队赢盘 {asian['cover']*100:.0f}%")
            if fair is not None:
                gap = line - fair
                if gap >= 0.25:
                    verdict = f"亚盘比欧指多让 {gap:.2f} 球（亚盘更看好主队）"
                elif gap <= -0.25:
                    verdict = f"亚盘比欧指少让 {abs(gap):.2f} 球（亚盘更看好客队）"
                else:
                    verdict = "两个市场一致"
                print(f"  分歧   {verdict}")
            if dist:
                print(f"  推算   让{line:+.0f}  让胜 {cover*100:.0f}% / 让平 {push*100:.0f}% / "
                      f"让负 {miss*100:.0f}%")
        else:
            print("  亚盘   这场 500 没有")
        print()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
