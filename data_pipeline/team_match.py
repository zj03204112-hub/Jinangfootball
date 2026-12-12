#!/usr/bin/env python3
"""Match a club name from one provider to the same club in another provider's list.

The movement tables store whichever name the odds site used (墨尔本胜利), while the results table
stores jingcai's short form (墨胜利). Without a bridge the two never join, which is why only five of
forty-two collected fixtures could be scored — the movement record was unusable for exactly the
reason it existed.

Three passes, cheapest first:

    exact        the same characters after normalisation
    alias        a hand-kept table of the differences between the two providers
    containment  one name fully contains the other (墨尔本胜利 / 墨胜利 after stripping 尔本)
    similarity   difflib ratio above a threshold

Anything below the threshold returns None rather than a guess, because a wrong join silently
poisons the backtest.

Usage:
    python data_pipeline/team_match.py --check
"""

from __future__ import annotations

import argparse
import difflib
import os
import re
import sqlite3
import sys
import unicodedata

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(REPO_ROOT, "football_model_database.sqlite")

# 两家数据源对同一支球队的写法差异，只收确实不同的
ALIASES = {
    "墨尔本胜利": "墨胜利", "墨尔本城": "墨尔本城", "布里斯班狮吼": "布里斯班",
    "中央海岸水手": "中央海岸", "纽卡斯尔喷气机": "纽喷气机", "西悉尼漫步者": "西悉尼",
    "惠灵顿凤凰": "惠灵顿", "珀斯光荣": "珀斯", "阿德莱德联": "阿德莱德",
    "清水鼓动": "清水鼓动", "神户胜利船": "神户胜利", "大阪钢巴": "大阪钢巴",
    "东京绿茵": "东京绿茵", "大阪樱花": "大阪樱花", "町田泽维亚": "町田泽维亚",
    "广岛三箭": "广岛三箭", "鹿岛鹿角": "鹿岛鹿角", "浦和红钻": "浦和红钻",
    "川崎前锋": "川崎前锋", "横滨水手": "横滨水手", "磐田喜悦": "磐田喜悦",
    "新泻天鹅": "新泻天鹅", "湘南比马": "湘南比马", "柏太阳神": "柏太阳神",
    "曼彻斯特城": "曼城", "曼彻斯特联": "曼联", "纽卡斯尔联": "纽卡斯尔",
    "托特纳姆热刺": "热刺", "伍尔弗汉普顿": "狼队", "诺丁汉森林": "诺丁汉",
    "布莱顿": "布莱顿", "西汉姆联": "西汉姆", "水晶宫": "水晶宫",
    "巴黎圣日耳曼": "巴黎圣曼", "拜仁慕尼黑": "拜仁", "多特蒙德": "多特蒙德",
    "门兴格拉德巴赫": "门兴", "勒沃库森": "勒沃库森", "沃尔夫斯堡": "沃尔夫斯堡",
    "国际米兰": "国际米兰", "AC米兰": "AC米兰", "尤文图斯": "尤文图斯",
    "那不勒斯": "那不勒斯", "亚特兰大": "亚特兰大", "罗马": "罗马",
    "拉齐奥": "拉齐奥", "佛罗伦萨": "佛罗伦萨", "博洛尼亚": "博洛尼亚",
    "皇家马德里": "皇马", "巴塞罗那": "巴萨", "马德里竞技": "马竞",
    "塞维利亚": "塞维利亚", "比利亚雷亚尔": "比利亚雷亚尔", "皇家贝蒂斯": "贝蒂斯",
    "毕尔巴鄂竞技": "毕尔巴鄂", "皇家社会": "皇家社会", "巴伦西亚": "巴伦西亚",
}

# 去掉不影响身份的词
NOISE = re.compile(r"(足球俱乐部|俱乐部|足球|FC|CF|SC|AFC|队|市|城队|联队)$", re.IGNORECASE)


def normalize(name: str) -> str:
    """Fold width, case and the suffixes that carry no identity."""
    if not name:
        return ""
    text = unicodedata.normalize("NFKC", str(name)).strip()
    text = re.sub(r"\s+", "", text)
    text = NOISE.sub("", text)
    return text


def resolve(name: str, candidates: list[str], threshold: float = 0.86) -> tuple[str, float] | None:
    """The candidate that names the same club, with the score that justified it."""
    target = normalize(name)
    if not target:
        return None

    mapped = ALIASES.get(name) or ALIASES.get(target)
    if mapped:
        for candidate in candidates:
            if normalize(candidate) == normalize(mapped):
                return candidate, 1.0

    for candidate in candidates:
        if normalize(candidate) == target:
            return candidate, 1.0

    best, best_score = None, 0.0
    for candidate in candidates:
        other = normalize(candidate)
        if not other:
            continue
        if target in other or other in target:
            score = 0.95
            # 包含关系里，短名字太短就不可信（"罗马" 会吃掉 "罗马尼亚"）
            if min(len(target), len(other)) <= 2 and len(target) != len(other):
                score = 0.6
        else:
            score = difflib.SequenceMatcher(None, target, other).ratio()
        if score > best_score:
            best, best_score = candidate, score
    if best is not None and best_score >= threshold:
        return best, best_score
    return None


def squad(connection: sqlite3.Connection) -> list[str]:
    """Every club name the results table knows."""
    names = set()
    for row in connection.execute("SELECT DISTINCT home FROM jc_history WHERE home IS NOT NULL"):
        names.add(row[0])
    for row in connection.execute("SELECT DISTINCT away FROM jc_history WHERE away IS NOT NULL"):
        names.add(row[0])
    return sorted(names)


def pair(home: str, away: str, connection: sqlite3.Connection) -> tuple[str, str] | None:
    """Resolve both sides together, and refuse a fixture that collapses onto one club."""
    known = squad(connection)
    left = resolve(home, known)
    right = resolve(away, known)
    if not left or not right:
        return None
    if left[0] == right[0]:
        return None
    return left[0], right[0]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="report the join rate on asian_movement")
    args = parser.parse_args()

    connection = sqlite3.connect(DB)
    connection.row_factory = sqlite3.Row

    if not args.check:
        parser.print_help()
        return 0

    fixtures = {}
    for row in connection.execute(
            "SELECT DISTINCT fid, home, away FROM asian_movement"):
        fixtures[row["fid"]] = (row["home"], row["away"])
    scored = {(r["home"], r["away"]) for r in connection.execute(
        "SELECT home, away FROM jc_history WHERE home_score >= 0")}

    hit = miss = none = 0
    misses = []
    for fid, (home, away) in fixtures.items():
        if (home, away) in scored:
            hit += 1
            continue
        matched = pair(home, away, connection)
        if matched and matched in scored:
            hit += 1
        elif matched:
            miss += 1
            misses.append((home, away, matched, "有映射但无赛果"))
        else:
            none += 1
            misses.append((home, away, None, "无映射"))

    total = len(fixtures)
    print(f"asian_movement {total} 场")
    print(f"  直接匹配   {hit}")
    print(f"  无法对赛果 {miss + none}")
    for home, away, matched, why in misses[:10]:
        print(f"    {home}-{away} → {matched}（{why}）")
    print(f"\n可对接率 {hit}/{total} = {100*hit/total:.0f}%" if total else "")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
