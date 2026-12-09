#!/usr/bin/env python3
"""Client for the honghuo66 data API, which carries proper league tables.

The site at data.honghuo66.com is a single-page app; every request it makes is a form post to
match-api.honghuo66.com whose body is the AES-192-CBC ciphertext of a JSON envelope. The key and
the all-zero IV ship inside the front-end bundle, so the same calls can be reproduced:

    POST https://match-api.honghuo66.com/api/{path}
    request=<base64 AES( {"header": {...}, "body": {...}} )>

Two things to know. Each request must be encrypted fresh — replaying a ciphertext returns 403.
And responses come back as plain JSON.

Endpoints used here:

    sports/basetournav        the league list with tournament ids
    sports/basetournavtop     top-level regions, and the cups behind them
    sports/baseseason         seasons for one tournament
    sports/baseteamrank       the league table, split into groupTables / home / away
    sports/BaseTourByGameId   tournament metadata

Usage:
    python data_pipeline/honghuo.py --leagues
    python data_pipeline/honghuo.py --table 英超
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from aes_cbc import encrypt_to_base64  # noqa: E402

HOST = "https://match-api.honghuo66.com/api/"
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"),
    "Accept": "*/*",
    "Accept-Encoding": "gzip",
    "Accept-Language": "zh-CN,zh;q=0.9",
    "Origin": "https://data.honghuo66.com",
    "Referer": "https://data.honghuo66.com/",
    "Content-Type": "application/x-www-form-urlencoded",
}

# 我们库里的联赛叫法 → 红火的 tournamentId
ALIASES = {
    "英超": 1157, "西甲": 1209, "德甲": 1357, "意甲": 1289, "法甲": 1585,
    "日职": 1708, "日职联": 1708, "日乙": 1718, "日职乙": 1718,
    "韩职": 1773, "韩K1联": 1773, "澳超": 1812, "巴甲": 1721, "美职足": 1612,
    "美职联": 1612, "英冠": 1164, "德乙": 1373, "法乙": 1137, "葡超": 1310,
    "荷甲": 1315, "瑞超": 1511, "瑞典超": 1511, "挪超": 1274, "亚冠": 2430,
    "亚精英联": 2430,
}


def _envelope(body: dict) -> str:
    payload = {
        "header": {
            "uuid": str(uuid.uuid4()), "platformCode": "h5mobile", "appVersion": "4.0.2",
            "platformVersion": "4.0.2", "userID": "", "userType": 1,
            "cmdName": "h5_itou", "cmdId": 0, "token": "", "action": "",
        },
        "body": body,
    }
    return encrypt_to_base64(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))


def call(path: str, body: dict | None = None, retries: int = 2) -> dict:
    """Post one request. A ciphertext may be used once, so it is generated per attempt."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    last: Exception | None = None
    for _ in range(retries + 1):
        form = urllib.parse.urlencode({"request": _envelope(body or {})}).encode()
        request = urllib.request.Request(f"{HOST}{path}", data=form, headers=HEADERS)
        try:
            with opener.open(request, timeout=40) as response:
                raw = response.read()
                if response.headers.get("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
            payload = json.loads(raw.decode("utf-8", "replace"))
            if int(payload.get("errcode") or payload.get("code") or 0) != 0:
                raise RuntimeError(payload.get("msg") or "api error")
            return payload.get("data") or {}
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError,
                RuntimeError, ValueError) as error:
            last = error
    raise RuntimeError(f"honghuo {path} failed: {last}")


def leagues() -> list[dict]:
    return call("sports/basetournav") or []


def seasons(tournament_id: int) -> list[dict]:
    return call("sports/baseseason", {"tournamentId": tournament_id}) or []


def table(tournament_id: int, season_id: int) -> list[dict]:
    """The league table, flattened across whichever grouping the competition uses."""
    data = call("sports/baseteamrank",
                {"tournamentId": tournament_id, "seasonId": season_id}) or {}
    rows: list[dict] = []
    for key in ("groupTables", "homeGroupTables", "awayGroupTables"):
        for group in data.get(key) or []:
            for entry in group.get("tableList") or []:
                rows.append({
                    "group": group.get("groupName") or group.get("phaseName") or "",
                    "rank": entry.get("rank"),
                    "team": entry.get("teamName"),
                    "team_id": entry.get("teamId"),
                    "played": (entry.get("win") or 0) + (entry.get("draw") or 0)
                              + (entry.get("loss") or 0),
                    "won": entry.get("win"), "drawn": entry.get("draw"),
                    "lost": entry.get("loss"),
                    "goals": entry.get("goals"), "against": entry.get("goalsLost"),
                    "points": entry.get("points"),
                    "note": entry.get("promotionName"),
                })
    return rows


def current_season(tournament_id: int) -> int | None:
    rows = seasons(tournament_id)
    for row in rows:
        name = row.get("seasonName") or ""
        if "2026" in name:
            return row.get("seasonId")
    return rows[0].get("seasonId") if rows else None


def find(name: str) -> int | None:
    if name in ALIASES:
        return ALIASES[name]
    for league in leagues():
        title = league.get("tournamentName") or ""
        if name and (name in title or title in name):
            return league.get("tournamentId")
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--leagues", action="store_true", help="list known tournaments")
    parser.add_argument("--table", help="print the league table for a competition name")
    args = parser.parse_args()

    if args.leagues:
        for league in leagues():
            print(f"{league.get('tournamentId'):>6}  {league.get('tournamentName')} "
                  f"({league.get('regionName')})")
        return 0

    if args.table:
        tournament_id = find(args.table)
        if not tournament_id:
            print(f"找不到 {args.table}")
            return 1
        season_id = current_season(tournament_id)
        rows = table(tournament_id, season_id)
        print(f"{args.table}  赛季 {season_id}  共 {len(rows)} 行")
        for row in rows[:12]:
            print(f"  {row['rank']:>2} {row['team']:<8} 场{row['played']:>2} "
                  f"胜{row['won']:>2} 平{row['drawn']:>2} 负{row['lost']:>2} "
                  f"{row['goals']}:{row['against']} 积分{row['points']}")
        return 0

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
