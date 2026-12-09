#!/usr/bin/env python3
"""Merge the locally collected Bet365 prices into the archive CSV.

The hourly workflow only sees what the two public feeds publish, and neither of them keeps a
usable opening-versus-closing record: jingcai prices are fixed for a fixture, and 500.com stores
one value per day. Bet365 does move, and its full change history was collected separately into
the model database. This script folds that history into the same CSV so the page can show a real
opening-to-closing movement alongside the result.

It adds rows for fixtures the workflow has never seen, and never overwrites a jingcai or 500.com
value.

Usage:
    python data_pipeline/export_bet365_nodes.py
    python data_pipeline/export_bet365_nodes.py --limit 6000
"""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from archive_odds import COLUMNS, REPO_ROOT, blank, load, save  # noqa: E402

DB = os.path.join(REPO_ROOT, "football_model_database.sqlite")


def opening(row: dict) -> str:
    values = [row.get("opening_home"), row.get("opening_draw"), row.get("opening_away")]
    if not all(values):
        return ""
    return ",".join(f"{float(v):g}" for v in values)


def closing(row: dict) -> str:
    values = [row.get("live_home"), row.get("live_draw"), row.get("live_away")]
    if not all(values):
        return ""
    return ",".join(f"{float(v):g}" for v in values)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=8000)
    args = parser.parse_args()

    if not os.path.exists(DB):
        print("model database not found; nothing to export")
        return 0

    connection = sqlite3.connect(DB)
    connection.row_factory = sqlite3.Row
    nodes = [dict(r) for r in connection.execute(
        """SELECT match_date, match_num, home, away, kickoff,
                  opening_home, opening_draw, opening_away,
                  live_home, live_draw, live_away, changes
           FROM bet365_nodes2
           ORDER BY match_date DESC
           LIMIT ?""", (args.limit,))]
    results = {}
    for r in connection.execute(
            """SELECT match_date, matchnum, home_score, away_score, result_spf, result_hhad,
                      league, asian_hand, europe_avg, overunder
               FROM jc_history WHERE result_spf IS NOT NULL"""):
        results[(r["match_date"], r["matchnum"])] = dict(r)

    rows = load()
    added = updated = 0
    for node in nodes:
        key = (node["match_date"], node["match_num"])
        row = rows.get(key)
        if row is None:
            row = blank(node["match_date"], node["match_num"])
            added += 1
        else:
            updated += 1
        row.setdefault("b365_open", "")
        row["home"] = row.get("home") or node.get("home") or ""
        row["away"] = row.get("away") or node.get("away") or ""
        row["kickoff"] = row.get("kickoff") or node.get("kickoff") or ""
        row["b365_open"] = opening(node) or row.get("b365_open", "")
        row["b365_close"] = closing(node) or row.get("b365_close", "")
        row["b365_changes"] = str(node.get("changes") or "") or row.get("b365_changes", "")
        result = results.get((node["match_date"], node["match_num"]))
        if result:
            row["league"] = row.get("league") or result.get("league") or ""
            if not row.get("home_score") and result.get("home_score") is not None:
                row["home_score"] = str(result["home_score"])
                row["away_score"] = str(result["away_score"])
            row["result_spf"] = row.get("result_spf") or result.get("result_spf") or ""
            row["result_hhad"] = row.get("result_hhad") or result.get("result_hhad") or ""
            row["asian_open"] = row.get("asian_open") or result.get("asian_hand") or ""
            row["eu_open"] = row.get("eu_open") or result.get("europe_avg") or ""
            row["eu_close"] = row.get("eu_close") or result.get("europe_avg") or ""
            row["asian_close"] = row.get("asian_close") or result.get("asian_hand") or ""
            row["dxq_open"] = row.get("dxq_open") or result.get("overunder") or ""
            row["dxq_close"] = row.get("dxq_close") or result.get("overunder") or ""
        rows[key] = {k: row.get(k, "") for k in COLUMNS}

    save(rows)
    print(f"bet365: {len(nodes)} 场合并（新增 {added}，更新 {updated}），总计 {len(rows)} 行")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
