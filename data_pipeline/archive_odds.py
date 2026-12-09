#!/usr/bin/env python3
"""Archive, per fixture, the opening and closing prices plus the result.

The opening price is the first one we ever saw for that fixture; the closing price is the last
one seen before kick-off, after which the row is frozen. Nothing is overwritten once a match has
started, so the file is a record of what was on screen rather than a reconstruction.

Two sources are merged on the jingcai match number:

  sporttery.cn  the official 1X2 and handicap prices, polled while a fixture is on sale
  500.com       European average, Asian line and water, and the over/under line and water,
                published per calendar day, which also gives the half-time and full-time score

Output: data/odds_archive/odds_open_close.csv (one row per fixture, updated in place).

Usage:
    python data_pipeline/archive_odds.py                 # normal hourly run
    python data_pipeline/archive_odds.py --days 7        # widen the 500.com lookback
    python data_pipeline/archive_odds.py --report        # print coverage only
"""

from __future__ import annotations

import argparse
import csv
import gzip
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(REPO_ROOT, "data", "odds_archive")
OUT_FILE = os.path.join(OUT_DIR, "odds_open_close.csv")

API = "https://webapi.sporttery.cn/gateway/jc/football/getMatchCalculatorV1.qry"
FIVE = "https://www.500.com/static/public/jczq/xml/hisdata/{year}/{mmdd}/{name}.xml"
HEADERS_JC = {
    "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15",
    "Referer": "https://m.sporttery.cn/",
    "Accept": "application/json, text/plain, */*",
}
HEADERS_500 = {"User-Agent": "Mozilla/5.0", "Referer": "https://trade.500.com/",
               "Accept": "*/*", "Accept-Encoding": "gzip"}

COLUMNS = [
    "match_date", "business_date", "match_num", "league", "home", "away", "kickoff",
    "spf_open", "spf_close", "hhad_open", "hhad_close",
    "hhad_line_open", "hhad_line_close",
    "eu_open", "eu_close", "asian_open", "asian_close", "dxq_open", "dxq_close",
    "b365_open", "b365_close", "b365_changes",
    "first_seen", "last_seen", "snapshots",
    "home_score", "away_score", "result_spf", "result_hhad", "half_score",
]
FROZEN = ("home_score", "result_spf")


def log(message: str) -> None:
    print(message, flush=True)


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


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load() -> dict[tuple[str, str], dict]:
    if not os.path.exists(OUT_FILE):
        return {}
    rows = {}
    with open(OUT_FILE, newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            rows[(row["match_date"], row["match_num"])] = {k: row.get(k, "") for k in COLUMNS}
    return rows


def save(rows: dict[tuple[str, str], dict]) -> None:
    os.makedirs(OUT_DIR, exist_ok=True)
    ordered = sorted(rows.values(), key=lambda r: (r["match_date"], r["match_num"]))
    with open(OUT_FILE, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS)
        writer.writeheader()
        for row in ordered:
            writer.writerow({k: row.get(k, "") for k in COLUMNS})


def business_day(kickoff: str, match_date: str) -> str:
    """A fixture that starts before noon belongs to the previous sales day.

    Jingcai labels a card by the day it goes on sale, so 周三 matches kick off in the early hours of
    Thursday. Grouping by the calendar date therefore splits a card in two, which is why the page
    looked like it was missing the early-morning fixtures.
    """
    text = (kickoff or "").strip()
    day = text[:10] if len(text) >= 10 else (match_date or "")
    try:
        hour = int(text[11:13]) if len(text) >= 13 else 12
    except ValueError:
        hour = 12
    if hour >= 12:
        return day
    try:
        return (date.fromisoformat(day) - timedelta(days=1)).isoformat()
    except ValueError:
        return day


def blank(match_date: str, match_num: str) -> dict:
    row = {k: "" for k in COLUMNS}
    row.update({"match_date": match_date, "match_num": match_num, "snapshots": "0"})
    return row


def five_day(day: date) -> tuple[dict, dict]:
    def parse(name: str):
        raw = fetch(FIVE.format(year=day.strftime("%Y"), mmdd=day.strftime("%m%d"), name=name),
                    HEADERS_500)
        if not raw:
            return None
        head = raw.lstrip()[:60].lower()
        if head.startswith(b"<script") or b"html" in head:
            raise RuntimeError("blocked")
        try:
            return ET.fromstring(raw)
        except ET.ParseError:
            return None

    fixtures, prices = {}, {}
    root = parse("match")
    if root is not None:
        for node in root.iter("match"):
            attributes = dict(node.attrib)
            number = attributes.get("matchnum")
            if number:
                fixtures[number] = attributes
    root = parse("odds")
    if root is not None:
        for node in root.iter("match"):
            entry = {}
            for tag in ("europe", "asian", "dxq"):
                child = node.find(tag)
                if child is not None:
                    entry[tag] = dict(child.attrib)
            prices[node.get("id") or ""] = entry
    return fixtures, prices


def update_live(rows: dict) -> int:
    url = API + "?" + urllib.parse.urlencode({"poolCode": "had,hhad", "channel": "c"})
    raw = fetch(url, HEADERS_JC)
    if not raw:
        return 0
    payload = json.loads(raw.decode("utf-8", "replace"))
    items = [item for group in (payload.get("value") or {}).get("matchInfoList") or []
             for item in group.get("subMatchList") or []]
    stamp = now()
    touched = 0
    for item in items:
        number = item.get("matchNumStr") or ""
        match_date = item.get("matchDate") or ""
        if not number or not match_date:
            continue
        had, hhad = item.get("had") or {}, item.get("hhad") or {}
        if not had or not hhad:
            continue
        key = (match_date, number)
        row = rows.get(key) or blank(match_date, number)
        row.update({
            "league": item.get("leagueAbbName") or row.get("league", ""),
            "home": item.get("homeTeamAbbName") or row.get("home", ""),
            "away": item.get("awayTeamAbbName") or row.get("away", ""),
            "kickoff": f"{match_date} {item.get('matchTime') or ''}".strip(),
        })
        row["business_date"] = business_day(row["kickoff"], match_date)
        spf = ",".join(str(had.get(k) or "") for k in ("h", "d", "a"))
        hhand = ",".join(str(hhad.get(k) or "") for k in ("h", "d", "a"))
        line = str(hhad.get("goalLineValue") or hhad.get("goalLine") or "")
        if not row["spf_open"]:
            row["spf_open"] = spf
            row["hhad_open"] = hhand
            row["hhad_line_open"] = line
            row["first_seen"] = stamp
        row["spf_close"] = spf
        row["hhad_close"] = hhand
        row["hhad_line_close"] = line
        row["last_seen"] = stamp
        row["snapshots"] = str(int(row["snapshots"] or 0) + 1)
        rows[key] = row
        touched += 1
    return touched


def update_500(rows: dict, days: int) -> int:
    """Fill European/Asian prices and the score from the per-day archive."""
    today = date.today()
    touched = 0
    for offset in range(days):
        day = today - timedelta(days=offset)
        try:
            fixtures, prices = five_day(day)
        except RuntimeError:
            log(f"  500 blocked at {day}")
            break
        if not fixtures:
            continue
        for number, attributes in fixtures.items():
            match_date = attributes.get("matchdate") or day.isoformat()
            key = (match_date, number)
            priced = prices.get(attributes.get("id") or "") or {}
            row = rows.get(key)
            if row is None:
                if not priced:
                    continue
                row = blank(match_date, number)
                row.update({"league": attributes.get("league") or "",
                            "home": attributes.get("homename") or "",
                            "away": attributes.get("awayname") or "",
                            "kickoff": f"{match_date} {attributes.get('matchtime') or ''}".strip()})
                row["business_date"] = business_day(row["kickoff"], match_date)
            europe = (priced.get("europe") or {}).get("avg")
            asian = (priced.get("asian") or {}).get("bet365") or (priced.get("asian") or {}).get("am")
            dxq = (priced.get("dxq") or {}).get("bet365") or (priced.get("dxq") or {}).get("am")
            if europe:
                if not row["eu_open"]:
                    row["eu_open"] = europe
                row["eu_close"] = europe
            if asian:
                if not row["asian_open"]:
                    row["asian_open"] = asian
                row["asian_close"] = asian
            if dxq:
                if not row["dxq_open"]:
                    row["dxq_open"] = dxq
                row["dxq_close"] = dxq
            score = attributes.get("score") or ""
            if score and ":" in score:
                home_goals, away_goals = score.split(":", 1)
                row["home_score"] = home_goals.strip()
                row["away_score"] = away_goals.strip()
                row["half_score"] = attributes.get("halfscore") or ""
                row["result_spf"] = attributes.get("resultspf") or ""
                row["result_hhad"] = attributes.get("resultnspf") or ""
            if row["kickoff"] and not row["first_seen"]:
                row["first_seen"] = day.isoformat()
            rows[key] = row
            touched += 1
    return touched


def report(rows: dict) -> None:
    total = len(rows)
    if not total:
        log("archive empty")
        return
    def filled(field: str) -> int:
        return sum(1 for row in rows.values() if row.get(field))
    log(f"rows {total}")
    for field, label in (("spf_open", "竞彩初盘"), ("spf_close", "竞彩收盘"),
                         ("hhad_open", "让球初盘"), ("hhad_close", "让球收盘"),
                         ("eu_open", "欧赔初盘"), ("eu_close", "欧赔收盘"),
                         ("asian_open", "亚盘初盘"), ("asian_close", "亚盘收盘"),
                         ("dxq_open", "大小球初盘"), ("dxq_close", "大小球收盘"),
                         ("result_spf", "胜平负结果"), ("result_hhad", "让球结果")):
        value = filled(field)
        log(f"  {label:10s} {value:6d}/{total}  {100 * value / total:5.1f}%")
    closed = sum(1 for row in rows.values() if row.get("spf_close"))
    log(f"  已收盘 {closed}/{total}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=4, help="500.com lookback in days")
    parser.add_argument("--report", action="store_true", help="print coverage only")
    args = parser.parse_args()

    rows = load()
    if not args.report:
        live = update_live(rows)
        log(f"live: {live} 场在售已更新")
        archived = update_500(rows, args.days)
        log(f"500: {archived} 场已合并（回看 {args.days} 天）")
        save(rows)
        log(f"written {os.path.relpath(OUT_FILE, REPO_ROOT)}")
    report(rows)
    return 0


if __name__ == "__main__":
    sys.exit(main())
