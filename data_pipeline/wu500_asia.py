#!/usr/bin/env python3
"""Pull the Asian handicap from 500.com's odds pages, keyed by their own fixture id.

The per-day XML archive only covers matches that have finished. The odds pages carry the live
book, but they address a fixture by a different id and load the tables by ajax:

    https://odds.500.com/fenxi1/inc/yazhiajax.php?fid={fid}&id={company}

which returns a JSON array of HTML rows, newest first:

    <tr><td>0.830</td><td>一球</td><td>1.010</td><td>12-09 21:39</td></tr>

so each row is the home water, the line, the away water and the timestamp. That is the full change
history for one bookmaker, which is what makes the closing line readable.

The fixture ids come from the odds site's front page, which lists the fixtures it is currently
serving; the same page's titles carry the team names, so a fixture can be matched by name.

Usage:
    python data_pipeline/wu500_asia.py --list
    python data_pipeline/wu500_asia.py --match 利物浦-波尔图
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import re
import sys
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from asian_index import devig_water, parse_line  # noqa: E402

HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"),
    "Accept": "*/*",
    "Accept-Encoding": "gzip",
    "Accept-Language": "zh-CN,zh;q=0.9",
    "X-Requested-With": "XMLHttpRequest",
    "Referer": "https://www.500.com/",
}
INDEX = "https://odds.500.com/"
PAGE = "https://odds.500.com/fenxi/yazhi-{fid}.shtml"
AJAX = "https://odds.500.com/fenxi1/inc/yazhiajax.php?fid={fid}&id={company}"

# 500.com 的亚盘公司编号里有数据的这些
COMPANIES = [2, 3, 4, 5, 6, 9]
ROW = re.compile(
    r"<td[^>]*>([\d.]+)</td><td>([^<]*)</td><td[^>]*>([\d.]+)</td><td>([\d\- :]+)</td>")


def fetch(url: str, timeout: int = 25) -> str | None:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(urllib.request.Request(url, headers=HEADERS), timeout=timeout) as response:
            raw = response.read()
            if response.headers.get("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError):
        return None
    for encoding in ("gb18030", "utf-8"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def fixtures() -> dict[str, str]:
    """Fixture id to title, from the odds front page."""
    page = fetch(INDEX)
    if not page:
        return {}
    return {fid: f"https://odds.500.com/fenxi/yazhi-{fid}.shtml"
            for fid in sorted(set(re.findall(r"yazhi-(\d+)", page)))}


def title_of(fid: str) -> str:
    page = fetch(PAGE.format(fid=fid))
    if not page:
        return ""
    match = re.search(r"<title>(.*?)</title>", page)
    return (match.group(1) if match else "").replace("-亚指对比-500彩票网", "").strip()


def company_rows(fid: str, company: int) -> list[dict]:
    raw = fetch(AJAX.format(fid=fid, company=company))
    if not raw:
        return []
    try:
        rows = json.loads(raw)
    except ValueError:
        return []
    out = []
    for row in rows:
        match = ROW.search(row)
        if not match:
            continue
        home_water, line, away_water, when = match.groups()
        out.append({"home_water": home_water, "line_text": line,
                    "line": parse_line(line), "away_water": away_water,
                    "time": when.strip(),
                    "cover": devig_water(home_water, away_water)})
    return out


def asian_for(fid: str) -> dict:
    """Closing line per company, plus the aggregate the market is actually at."""
    books = []
    for company in COMPANIES:
        rows = company_rows(fid, company)
        if not rows:
            continue
        closing = rows[0]          # 最新的在最前
        opening = rows[-1]
        if closing["line"] is None or closing["cover"] is None:
            continue
        books.append({"company": company, **closing,
                      "opening_line": opening["line"],
                      "opening_cover": opening["cover"],
                      "opening_home_water": opening["home_water"],
                      "opening_away_water": opening["away_water"],
                      "opening_line_text": opening["line_text"],
                      "opening_time": opening["time"],
                      "moves": len(rows)})
    if not books:
        return {}
    lines = [b["line"] for b in books]
    covers = [b["cover"] for b in books]
    return {"books": books,
            "line": sum(lines) / len(lines),
            "line_spread": max(lines) - min(lines),
            "cover": sum(covers) / len(covers),
            "cover_spread": max(covers) - min(covers)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list", action="store_true", help="list fixture titles")
    parser.add_argument("--match", help="team names, e.g. 利物浦-波尔图")
    args = parser.parse_args()

    ids = fixtures()
    if args.list:
        for fid in ids:
            print(f"{fid}  {title_of(fid)}")
        return 0

    if args.match:
        target = args.match
        for fid in ids:
            title = title_of(fid)
            if target in title:
                data = asian_for(fid)
                print(f"{title}  fid={fid}")
                for book in data.get("books", []):
                    print(f"  公司{book['company']:<2} {book['home_water']} {book['line_text']} "
                          f"{book['away_water']}  主队赢盘 {book['cover'] * 100:.0f}%  "
                          f"{book['moves']} 次变动  最新 {book['time']}")
                if data:
                    print(f"  合计 盘口 {data['line']:+.2f}（各家差 {data['line_spread']:.2f}）"
                          f"  主队赢盘 {data['cover'] * 100:.0f}%")
                return 0
        print("没有找到")
        return 1
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
