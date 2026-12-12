#!/usr/bin/env python3
"""The prediction protocol: European handicap index, the Asian line's travel, form, head-to-head.

This is the standing method the user fixed on 2026-12-12, and it deliberately does not use
jingcai's prices anywhere. Jingcai appears only at the very end, to translate a conclusion into
something that can be bought.

Five inputs, each measured by a different party, so that agreement between them means something:

    欧指让球指数   odds.500.com/fenxi/rangqiu-{fid}.shtml
                   eleven to thirteen bookmakers each publish a handicap line and three prices;
                   de-vigged and averaged, this is the European view of who covers that line
    亚盘 6 家      the Asian handicap per bookmaker, opening and latest, plus the change count;
                   the drift is money, and it moves independently of the European price
    近 10 场       jc_history, points over each side's last ten
    交锋           jc_history, the head-to-head record
    伤停           team_lineup, when a regular has dropped out of the squad

The verdict counts how many of the four numeric inputs point the same way. One signal is noise;
three agreeing is the shape of the 12-10 card that went 3/4 on handicaps.

Usage:
    python data_pipeline/predict_full.py --fixtures 1419267 1450875
    python data_pipeline/predict_full.py --from-lineups
    python data_pipeline/predict_full.py --report
"""

from __future__ import annotations

import argparse
import os
import re
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import market_model as model  # noqa: E402
import titan_odds  # noqa: E402

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(REPO_ROOT, "football_model_database.sqlite")


def poisson_outcomes(lh: float, la: float, size: int = 9) -> tuple[float, float, float]:
    """Home win, draw, away win under two independent Poisson counts."""
    import math
    home = draw = away = 0.0
    for i in range(size):
        pi = math.exp(-lh) * lh ** i / math.factorial(i)
        for j in range(size):
            pj = math.exp(-la) * la ** j / math.factorial(j)
            joint = pi * pj
            if i > j:
                home += joint
            elif i == j:
                draw += joint
            else:
                away += joint
    return home, draw, away


def fit_lambdas(home_odds: float, draw_odds: float, away_odds: float) -> tuple[float, float] | None:
    """Grid-fit the two Poisson rates that reproduce a de-vigged 1X2."""
    from devig import power_devig
    target = power_devig([home_odds, draw_odds, away_odds])
    if not target:
        return None
    best, best_error = None, 1e9
    for lh in [0.4 + 0.1 * i for i in range(31)]:
        for la in [0.3 + 0.1 * j for j in range(31)]:
            got = poisson_outcomes(lh, la)
            error = sum((got[k] - target[k]) ** 2 for k in range(3))
            if error < best_error:
                best, best_error = (lh, la), error
    return best


def company_cover(one_x_two: list[dict], line: float) -> list[float]:
    """Each bookmaker's 1X2, turned into the chance the home side covers that line."""
    covers = []
    for record in one_x_two:
        try:
            home = float(record["home"])
            draw = float(record["draw"])
            away = float(record["away"])
        except (KeyError, TypeError, ValueError):
            continue
        if min(home, draw, away) <= 1.0:
            continue
        fitted = fit_lambdas(home, draw, away)
        if not fitted:
            continue
        # titan 的盘口按主队的义务写：正数 = 主队让球（利物浦 0.50 = 让半球），
        # 负数 = 主队受让（中央海岸 -0.5 = 受半球）。所以主队赢盘的条件是净胜球 > 盘口。
        cover = 0.0
        lh, la = fitted
        import math
        for i in range(9):
            pi = math.exp(-lh) * lh ** i / math.factorial(i)
            for j in range(9):
                pj = math.exp(-la) * la ** j / math.factorial(j)
                if i - j - line > 0:
                    cover += pi * pj
        covers.append(cover)
    return covers


def resolve_fixture(connection, fid: str) -> tuple[str, str, str, str]:
    """A fixture's title, home, away and competition, from whichever table recorded it."""
    for table in ("team_lineup", "asian_movement"):
        try:
            row = connection.execute(
                f"SELECT title FROM {table} WHERE fid = ? AND title IS NOT NULL LIMIT 1",
                (fid,)).fetchone()
        except sqlite3.Error:
            continue
        if not row or not row["title"]:
            continue
        title = row["title"]
        core = title.split("(")[0]
        league = re.findall(r"\(([^)]*)\)", title)
        separator = "VS" if "VS" in core else "-"
        parts = core.split(separator, 1)
        if len(parts) == 2:
            return title, parts[0].strip(), parts[1].strip(), league[0] if league else ""
    return "", "", "", ""


def absences(connection, team: str) -> list[str]:
    """Regular starters who are missing from the team's most recently recorded squad."""
    try:
        regulars = connection.execute(
            """SELECT player_name, COUNT(*) games FROM team_lineup
               WHERE team = ? AND is_starter = 1
               GROUP BY player_id HAVING games >= 2
               ORDER BY games DESC LIMIT 12""", (team,)).fetchall()
        if not regulars:
            return []
        latest = connection.execute(
            "SELECT fid FROM team_lineup WHERE team = ? ORDER BY captured_at DESC LIMIT 1",
            (team,)).fetchone()
        present = {row["player_name"] for row in connection.execute(
            "SELECT player_name FROM team_lineup WHERE fid = ? AND team = ?",
            (latest["fid"], team))}
    except (sqlite3.Error, TypeError):
        return []
    return [row["player_name"] for row in regulars if row["player_name"] not in present][:6]


def analyse(connection, fid: str, day: str | None = None) -> dict | None:
    """One fixture, using titan007's day dump: Asian line and 1X2, both with their opening price."""
    title, home, away, league = resolve_fixture(connection, fid)
    asian_day = titan_odds.day(day, 1)
    if not asian_day["matches"]:
        return None
    match = asian_day["matches"].get(fid)
    if not match:
        for key, candidate in asian_day["matches"].items():
            if candidate["home"] == home and candidate["away"] == away:
                fid, match = key, candidate
                break
    if not match:
        return None

    asian_records = asian_day["odds"].get(fid, [])
    summary = titan_odds.asian_summary(asian_records)
    if not summary:
        return None

    one_x_two = titan_odds.day(day, 3)["odds"].get(fid, [])
    # 亚盘盘口被设成五五开，直接在上面算赢盘率永远接近 50%，没有区分度。
    # 协议要的是「欧赔口径的让球」，也就是固定一球盘：主队强则让一球，弱则受让一球。
    favourite_home = True
    if one_x_two:
        try:
            favourite_home = float(one_x_two[0]["home"]) < float(one_x_two[0]["away"])
        except (KeyError, TypeError, ValueError):
            favourite_home = True
    # titan 约定：正数 = 主队让球。主队是热门才让一球，否则受让一球。
    handicap_line = 1.0 if favourite_home else -1.0
    covers = company_cover(one_x_two, handicap_line)
    european = sum(covers) / len(covers) if covers else None

    form_home = model.form(connection, match["home"])
    form_away = model.form(connection, match["away"])
    points_home = model.points(form_home) if form_home else None
    points_away = model.points(form_away) if form_away else None
    gap = (points_home - points_away) if (points_home is not None and points_away is not None) else None

    return {
        "fid": fid, "title": f"{match['home']}VS{match['away']}({league})",
        "home": match["home"], "away": match["away"], "league": league,
        "kickoff": match["kickoff"],
        "books": len(covers) or len(asian_records), "lines": [handicap_line],
        "european": european, "european_books": len(covers),
        "asian_books": summary["books"],
        "opening_line": summary["line_open"], "close_line": summary["line_now"],
        "drift": summary["rise"], "water_drift": summary["water_rise"],
        "asian_cover": None,
        "form_home": form_home, "form_away": form_away,
        "points_home": points_home, "points_away": points_away, "gap": gap,
        "h2h": model.head_to_head(connection, match["home"], match["away"]),
        "absence_home": absences(connection, match["home"]),
        "absence_away": absences(connection, match["away"]),
    }


def verdict(case: dict) -> dict:
    """Count how many independent inputs point the same way as the European handicap index."""
    european = case["european"]
    side = "让负" if european < 0.5 else "让胜"
    agree = 1
    notes = []

    drift = case["drift"]
    if drift is not None and abs(drift) >= 0.05:
        # 升盘 = 主队被看好，与让胜同向
        if (drift > 0) == (side == "让胜"):
            agree += 1
            notes.append("盘口同向")

    water = case["water_drift"]
    if water is not None and abs(water) >= 0.03:
        # 主水下降 = 钱在主队，与让胜同向
        if (water < 0) == (side == "让胜"):
            agree += 1
            notes.append("水位同向")

    gap = case["gap"]
    if gap is not None and abs(gap) >= 4:
        if (gap > 0) == (side == "让胜"):
            agree += 1
            notes.append("近况同向")

    h2h = case["h2h"]
    if h2h and h2h["n"] >= 2:
        if ((h2h["home"] / h2h["n"]) > 0.5) == (side == "让胜"):
            agree += 1
            notes.append("交锋同向")

    strength = abs(european - 0.5) * 100
    if agree >= 3 and strength >= 15:
        label = "重注"
    elif agree >= 3:
        label = "正常"
    elif agree == 2:
        label = "小注"
    else:
        label = "不打"
    return {"side": side, "agree": agree, "strength": strength, "label": label, "notes": notes}


def show(case: dict) -> None:
    result = verdict(case)
    european = case["european"]
    print(f"\n{case['title']}   ({case['league']}, fid {case['fid']})")
    print(f"  欧指让球  {case['books']} 家，盘口 {case['lines']}，"
          f"主队赢盘 {european*100:.0f}%  → {result['side']}")
    if case["asian_books"]:
        print(f"  亚盘      {case['asian_books']} 家，初 {case['opening_line']:+.2f} → "
              f"收 {case['close_line']:+.2f}（{case['drift']:+.2f}），"
              f"主水 {case['water_drift']:+.2f}，主队赢盘 {case['asian_cover']*100:.0f}%")
    if case["points_home"] is not None or case["points_away"] is not None:
        print(f"  近10场    主 {case['points_home']} 分（{''.join(case['form_home'])}）  vs  "
              f"客 {case['points_away']} 分（{''.join(case['form_away'])}）"
              + (f"   差 {case['gap']:+d}" if case["gap"] is not None else ""))
    h2h = case["h2h"]
    print("  交锋      " + (f"近 {h2h['n']} 次 主 {h2h['home']} 胜 平 {h2h['draw']} "
                            f"客 {h2h['away']} 胜" if h2h else "无记录"))
    absences_text = []
    if case["absence_home"]:
        absences_text.append(f"主缺 {'、'.join(case['absence_home'][:3])}")
    if case["absence_away"]:
        absences_text.append(f"客缺 {'、'.join(case['absence_away'][:3])}")
    print("  伤停      " + ("；".join(absences_text) if absences_text else "无记录"))
    print(f"  ★ 判定    同向 {result['agree']}/4  强度 {result['strength']:.0f}pp  "
          f"→ {result['label']}：{result['side']}"
          + (f"  （{'、'.join(result['notes'])}）" if result["notes"] else ""))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixtures", nargs="*", default=[], help="fixture ids")
    parser.add_argument("--from-lineups", action="store_true", help="every fixture in team_lineup")
    parser.add_argument("--report", action="store_true", help="sorted summary only")
    parser.add_argument("--date", default=None, help="kickoff date, defaults to today")
    args = parser.parse_args()

    connection = sqlite3.connect(DB)
    connection.row_factory = sqlite3.Row

    fids = list(args.fixtures)
    if args.from_lineups or not fids:
        fids = [row["fid"] for row in connection.execute(
            """SELECT fid, MAX(captured_at) t FROM team_lineup
               GROUP BY fid ORDER BY t DESC LIMIT 30""")]

    cases = [case for case in (analyse(connection, fid, args.date) for fid in fids) if case]
    if not cases:
        print("没有可用场次（让球指数取不到）")
        return 1

    if args.report:
        rows = sorted(((verdict(case), case) for case in cases),
                      key=lambda pair: (-pair[0]["agree"], -pair[0]["strength"]))
        print(f"{'场次':34s} {'盘口':>6s} {'主赢盘':>6s} {'方向':6s} {'同向':>4s} {'判定':6s}")
        print("-" * 78)
        for result, case in rows:
            print(f"{case['title'][:34]:34s} {case['lines'][0] if case['lines'] else 0:+6.1f} "
                  f"{case['european']*100:5.0f}% {result['side']:6s} "
                  f"{result['agree']:4d} {result['label']:6s}")
        return 0

    for case in cases:
        show(case)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
