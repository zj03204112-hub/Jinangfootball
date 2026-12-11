#!/usr/bin/env python3
"""Collect the full market set from sgodds.com, and keep the opening alongside the latest.

sgodds publishes one CSV per league with every market a bookmaker needs: the 1X2, the Asian line
and its two prices, over/under, total goals, correct score, half-time 1X2 and the nine half-time /
full-time combinations. It is the only source found that carries all of them, and — unlike
500.com's odds pages — it is reachable from GitHub's runners, so this runs on a schedule without
anything open anywhere.

The file is a snapshot, not a history, so each run merges rather than replaces: a fixture's first
sighting is kept as its opening price, and the current one as its latest. Running daily therefore
builds the opening-to-closing record that neither source publishes directly.

Output: data/odds_archive/sgodds_markets.csv, one row per fixture.

Usage:
    python data_pipeline/collect_sgodds_markets.py
    python data_pipeline/collect_sgodds_markets.py --report
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_FILE = os.path.join(REPO_ROOT, "data", "odds_archive", "sgodds_markets.csv")

INDEX = "https://sgodds.com/football/data"
BASE = "https://sgodds.com"
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"),
    "Accept": "text/html,application/xhtml+xml,text/csv,*/*",
}

# 12 个联赛的 CSV 后缀
LEAGUES = ["english-premier", "spanish-league", "italian-league", "german-league",
           "french-league", "dutch-league", "english-league-champ", "j-league",
           "k-league", "a-league", "swedish-league", "us-soccer-league"]

# 单值市场：CSV 列名 → 输出列名
SIMPLE = {
    "Ah_01_Hcap": "ah_line",
    "Ah_01": "ah_home",
    "Ah_02": "ah_away",
    "Ft1X2_01": "ft_home",
    "Ft1X2_02": "ft_draw",
    "Ft1X2_03": "ft_away",
    "Ou_hcap": "ou_line",
    "Ou_01": "ou_over",
    "Ou_02": "ou_under",
    "Ht1X2_01": "ht_home",
    "Ht1X2_02": "ht_draw",
    "Ht1X2_03": "ht_away",
}

# 多结果市场：列名前缀 → 输出列名（存成 JSON，按赔率从低到高，最多存 6 个）
MULTI = {
    "Tg_": "total_goals",
    "Pts_": "correct_score",
    "Htft_": "half_full",
    "Httg_": "ht_total_goals",
}

FIELDS = ["snapshot", "id", "match", "start_time", "league", "result"] + \
         list(SIMPLE.values()) + list(MULTI.values()) + \
         ["opening_snapshot"] + [f"open_{v}" for v in SIMPLE.values()] + \
         [f"open_{v}" for v in MULTI.values()] + ["first_seen", "last_seen"]


def fetch(url: str, timeout: int = 40) -> bytes | None:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(urllib.request.Request(url, headers=HEADERS), timeout=timeout) as response:
            return response.read()
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError):
        return None


def links() -> dict[str, str]:
    """The download links change every time the page is generated, so they are matched by slug."""
    raw = fetch(INDEX)
    if not raw:
        return {}
    page = raw.decode("utf-8", "replace")
    found = {}
    for league in LEAGUES:
        match = re.search(r'href="([^"]*' + re.escape(league) + r'\.csv)"', page)
        if not match:
            continue
        href = match.group(1)
        found[league] = href if href.startswith("http") else BASE + href
    return found


def multi(raw: dict, prefix: str) -> str:
    """Keep the shortest-priced outcomes of a multi-outcome market, as a compact pair list."""
    items = []
    for key, value in raw.items():
        if not key.startswith(prefix):
            continue
        try:
            price = float(value)
        except (TypeError, ValueError):
            continue
        if price <= 1.0:
            continue
        items.append((key[len(prefix):], price))
    items.sort(key=lambda kv: kv[1])
    return json.dumps(items[:6], ensure_ascii=False) if items else ""


def load() -> dict[str, dict]:
    if not os.path.exists(OUT_FILE):
        return {}
    with open(OUT_FILE, newline="", encoding="utf-8") as handle:
        return {row["id"]: {k: row.get(k, "") for k in FIELDS} for row in csv.DictReader(handle)}


def save(rows: dict[str, dict]) -> None:
    os.makedirs(os.path.dirname(OUT_FILE), exist_ok=True)
    ordered = sorted(rows.values(), key=lambda r: (r.get("start_time", ""), r.get("id", "")))
    with open(OUT_FILE, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        for row in ordered:
            writer.writerow({k: row.get(k, "") for k in FIELDS})


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", action="store_true")
    parser.add_argument("--days", type=int, default=10,
                        help="keep fixtures starting within this many days either side")
    args = parser.parse_args()

    if args.report:
        rows = load()
        with_ah = sum(1 for r in rows.values() if r.get("ah_line"))
        with_ft = sum(1 for r in rows.values() if r.get("ft_home"))
        moved = sum(1 for r in rows.values()
                    if r.get("ah_line") and r.get("open_ah_line")
                    and r["ah_line"] != r["open_ah_line"])
        print(f"sgodds_markets: {len(rows)} 场  亚盘 {with_ah}  1X2 {with_ft}  盘口变动 {moved}")
        return 0

    targets = links()
    if not targets:
        print("取不到 sgodds 的下载链接")
        return 1
    print(f"联赛 {len(targets)} 个：" + "、".join(targets))

    now = datetime.now(timezone.utc)
    low = (now - timedelta(days=args.days)).strftime("%Y-%m-%d")
    high = (now + timedelta(days=args.days)).strftime("%Y-%m-%d")
    stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")

    rows = load()
    added = updated = 0
    for league, url in targets.items():
        blob = fetch(url, timeout=60)
        if not blob:
            print(f"  {league}: 下载失败")
            continue
        text = blob.decode("utf-8", "replace")
        reader = csv.DictReader(io.StringIO(text))
        kept = 0
        for raw in reader:
            start = (raw.get("Start Time") or "")[:10]
            if not start or start < low or start > high:
                continue
            key = (raw.get("ID") or "").strip()
            if not key:
                continue
            row = rows.get(key)
            fresh = row is None
            if fresh:
                row = {k: "" for k in FIELDS}
                row["id"] = key
                added += 1
            else:
                updated += 1
            row.update({
                "snapshot": stamp,
                "match": raw.get("Match") or row.get("match", ""),
                "start_time": raw.get("Start Time") or row.get("start_time", ""),
                "league": raw.get("League") or league,
                "result": raw.get("Result") or row.get("result", ""),
            })
            for source, target in SIMPLE.items():
                value = (raw.get(source) or "").strip()
                if value:
                    row[target] = value
                    if fresh:
                        row[f"open_{target}"] = value
            for prefix, target in MULTI.items():
                value = multi(raw, prefix)
                if value:
                    row[target] = value
                    if fresh:
                        row[f"open_{target}"] = value
            if fresh:
                row["opening_snapshot"] = stamp
                row["first_seen"] = stamp
            row["last_seen"] = stamp
            rows[key] = row
            kept += 1
        print(f"  {league}: {kept} 场在窗口内（累计 {len(rows)} 场）", flush=True)
        time.sleep(1.0)

    save(rows)
    moved = sum(1 for r in rows.values()
                if r.get("ah_line") and r.get("open_ah_line") and r["ah_line"] != r["open_ah_line"])
    print(f"完成：新增 {added}，更新 {updated}，共 {len(rows)} 场，盘口变动 {moved} → {OUT_FILE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
