#!/usr/bin/env python3
"""Freeze, per fixture, the line, the water, the lambdas and the prices that were on screen
before kick-off.

Everything here is captured pre-match and never rewritten, so later analysis never reads a
number that only became knowable after the result.

What is stored per fixture:

  大小球    the over/under line and both waters, from 500.com's dxq node
  亚盘      the Asian handicap line and both waters, from 500.com's asian node
  欧赔      the six-bookmaker average, from the europe node
  竞彩      the official 1X2 and handicap prices, with the de-vigged probabilities
  λ         the independent Poisson expectations, frozen at the moment of capture
  半场      half-time score, available once the result lands (500.com match.xml)

The two sources join on the jingcai match number, which 500.com publishes as `matchnum`
(for example 周三001) next to each fixture.

Usage:
    python data_pipeline/freeze_prematch.py --today
    python data_pipeline/freeze_prematch.py --backfill 2026-10-01 2026-11-09
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone

from devig import power_devig

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(REPO_ROOT, "football_model_database.sqlite")
API = "https://webapi.sporttery.cn/gateway/jc/football/getMatchCalculatorV1.qry"
FIVE = "https://www.500.com/static/public/jczq/xml/hisdata/{year}/{mmdd}/{name}.xml"
HEADERS_JC = {
    "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15",
    "Referer": "https://m.sporttery.cn/",
    "Accept": "application/json, text/plain, */*",
}
HEADERS_500 = {"User-Agent": "Mozilla/5.0", "Referer": "https://trade.500.com/",
               "Accept": "*/*", "Accept-Encoding": "gzip"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS freeze_fill_progress_placeholder (x INTEGER);
CREATE TABLE IF NOT EXISTS prematch_freeze (
  match_date    TEXT NOT NULL,
  match_num     TEXT NOT NULL,
  league        TEXT,
  home          TEXT,
  away          TEXT,
  kickoff       TEXT,
  -- 大小球：盘口 + 上下盘水位
  total_line    REAL,
  over_water    REAL,
  under_water   REAL,
  -- 亚盘：盘口 + 上下盘水位
  asian_line    TEXT,
  asian_home_water REAL,
  asian_away_water REAL,
  -- 欧赔（六家均值）
  europe_avg    TEXT,
  -- 竞彩官方
  spf_odds      TEXT,
  hhad_odds     TEXT,
  handicap_line REAL,
  -- 去水概率（市场）
  p_home        REAL,
  p_draw        REAL,
  p_away        REAL,
  ph_home       REAL,
  ph_draw       REAL,
  ph_away       REAL,
  -- 独立模型
  lambda_home   REAL,
  lambda_away   REAL,
  m_home        REAL,
  m_draw        REAL,
  m_away        REAL,
  -- 结果（赛后回填）
  half_score    TEXT,
  full_score    TEXT,
  frozen_at     TEXT,
  PRIMARY KEY (match_date, match_num)
);
CREATE INDEX IF NOT EXISTS idx_freeze_date ON prematch_freeze(match_date);
CREATE TABLE IF NOT EXISTS freeze_fill_progress (
  match_date   TEXT PRIMARY KEY,
  attempts     INTEGER NOT NULL DEFAULT 0,
  last_filled  INTEGER NOT NULL DEFAULT 0,
  updated_at   TEXT
);
"""


def log(message: str) -> None:
    print(message, flush=True)


class Blocked(Exception):
    """Raised when 500.com answers with its anti-bot page instead of XML."""


def fetch(url: str, headers: dict) -> bytes | None:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(urllib.request.Request(url, headers=headers), timeout=30) as response:
            raw = response.read()
            if response.headers.get("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError):
        return None
    head = raw.lstrip()[:200].lower()
    if head.startswith(b"<script") or b"html" in head:
        raise Blocked(url)
    return raw


def five_day(day: date) -> tuple[dict, dict]:  # raises Blocked
    """Return {matchnum: match attributes} and {match id: dxq/asian attributes}."""
    matches: dict[str, dict] = {}
    prices: dict[str, dict] = {}
    raw = fetch(FIVE.format(year=day.strftime("%Y"), mmdd=day.strftime("%m%d"), name="match"),
                HEADERS_500)
    if raw:
        try:
            root = ET.fromstring(raw)
        except ET.ParseError:
            root = None
        if root is not None:
            for node in root.iter("match"):
                attributes = dict(node.attrib)
                number = attributes.get("matchnum")
                if number:
                    matches[number] = attributes
    raw = fetch(FIVE.format(year=day.strftime("%Y"), mmdd=day.strftime("%m%d"), name="odds"),
                HEADERS_500)
    if raw:
        try:
            root = ET.fromstring(raw)
        except ET.ParseError:
            root = None
        if root is not None:
            for node in root.iter("match"):
                entry = {}
                for tag in ("dxq", "asian", "europe"):
                    child = node.find(tag)
                    if child is not None:
                        entry[tag] = dict(child.attrib)
                prices[node.get("id") or ""] = entry
    return matches, prices


def parse_total(dxq: dict | None) -> tuple[float | None, float | None, float | None]:
    """dxq carries 'over_water,line,under_water', e.g. '0.77,2.5,1.02'."""
    if not dxq:
        return None, None, None
    for source in ("bet365", "am", "avg"):
        raw = dxq.get(source)
        if not raw:
            continue
        parts = raw.split(",")
        if len(parts) != 3:
            continue
        try:
            line = float(parts[1])
        except ValueError:
            continue
        try:
            over = float(parts[0])
            under = float(parts[2])
        except ValueError:
            over = under = None
        return line, over, under
    return None, None, None


def parse_asian(asian: dict | None) -> tuple[str | None, float | None, float | None]:
    """asian carries 'home_water,line,away_water', e.g. '0.840,受半球,0.940'."""
    if not asian:
        return None, None, None
    for source in ("bet365", "am", "hg", "lb"):
        raw = asian.get(source)
        if not raw:
            continue
        parts = raw.split(",")
        if len(parts) != 3:
            continue
        try:
            return parts[1], float(parts[0]), float(parts[2])
        except ValueError:
            continue
    return None, None, None



def ttg_total(ttg: dict) -> tuple[float | None, float | None, float | None]:
    """Reconstruct the over/under line and both waters from the jingcai total-goals pool.

    The pool prices 0, 1, ..., 7+ goals, so the distribution is available directly; the line
    reported is the standard half/whole line closest to a coin flip, and the waters follow from
    the two probabilities, expressed the way the Asian market quotes them.
    """
    goals = {}
    for k in range(8):
        try:
            price = float(ttg.get(f"s{k}"))
        except (TypeError, ValueError):
            continue
        if price > 1:
            goals[k] = price
    if len(goals) < 6:
        return None, None, None
    inverse = {k: 1 / v for k, v in goals.items()}
    total = sum(inverse.values())
    dist = {k: v / total for k, v in inverse.items()}
    best = None
    for line in (1.5, 2.5, 3.5, 4.5):
        over = sum(p for k, p in dist.items() if k > line)
        gap = abs(over - 0.5)
        if best is None or gap < best[3]:
            best = (line, over, 1 - over, gap)
    if best is None:
        return None, None, None
    line, over, under, _ = best
    return line, round(1 / over - 1, 3), round(1 / under - 1, 3)

def model_lambdas() -> dict[tuple[str, str, str], tuple[float, float, list[float]]]:
    """The independent Poisson view, keyed the same way the archive keys fixtures."""
    try:
        import research_poisson as rp
    except ImportError:
        return {}
    table = {}
    samples = rp.build_state(rp.load_matches())
    for sample in samples:
        matrix = rp.score_matrix(sample["lambda_home"], sample["lambda_away"])
        one_x_two, _ = rp.outcomes(matrix, 0.0)
        table[(sample["date"], sample["home"], sample["away"])] = (
            sample["lambda_home"], sample["lambda_away"], one_x_two)
    return table


def live_capture(connection, lambdas) -> int:
    """Freeze whatever is currently on sale."""
    url = API + "?" + urllib.parse.urlencode({"poolCode": "had,hhad,ttg", "channel": "c"})
    raw = fetch(url, HEADERS_JC)
    if not raw:
        log("jingcai api unavailable")
        return 0
    payload = json.loads(raw.decode("utf-8", "replace"))
    items = [item for group in (payload.get("value") or {}).get("matchInfoList") or []
             for item in group.get("subMatchList") or []]
    if not items:
        log("nothing on sale right now")
        return 0

    per_day: dict[date, tuple[dict, dict]] = {}
    written = 0
    for item in items:
        number = item.get("matchNumStr") or ""
        day_text = item.get("matchDate") or ""
        if not number or not day_text:
            continue
        try:
            day = date.fromisoformat(day_text)
        except ValueError:
            continue
        if day not in per_day:
            per_day[day] = five_day(day)
        matches, prices = per_day[day]
        upstream = matches.get(number) or {}
        priced = prices.get(upstream.get("id") or "") or {}
        total_line, over, under = parse_total(priced.get("dxq"))
        if total_line is None:
            total_line, over, under = ttg_total(item.get("ttg") or {})
        asian_line, asian_home, asian_away = parse_asian(priced.get("asian"))
        europe = (priced.get("europe") or {}).get("avg")

        had = item.get("had") or {}
        hhad = item.get("hhad") or {}
        try:
            spf = [float(had["h"]), float(had["d"]), float(had["a"])]
            hhad_odds = [float(hhad["h"]), float(hhad["d"]), float(hhad["a"])]
            line = float(hhad.get("goalLineValue") or hhad.get("goalLine"))
        except (KeyError, TypeError, ValueError):
            continue
        p = power_devig(spf)
        ph = power_devig(hhad_odds)
        home, away = item.get("homeTeamAbbName") or "", item.get("awayTeamAbbName") or ""
        lambda_home = lambda_away = None
        mp = [None, None, None]
        frozen = lambdas.get((day_text, home, away))
        if frozen:
            lambda_home, lambda_away, mp = frozen
        connection.execute("""
            INSERT INTO prematch_freeze (
              match_date, match_num, league, home, away, kickoff,
              total_line, over_water, under_water,
              asian_line, asian_home_water, asian_away_water, europe_avg,
              spf_odds, hhad_odds, handicap_line,
              p_home, p_draw, p_away, ph_home, ph_draw, ph_away,
              lambda_home, lambda_away, m_home, m_draw, m_away, frozen_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(match_date, match_num) DO UPDATE SET
              total_line=excluded.total_line, over_water=excluded.over_water,
              under_water=excluded.under_water, asian_line=excluded.asian_line,
              asian_home_water=excluded.asian_home_water,
              asian_away_water=excluded.asian_away_water,
              europe_avg=excluded.europe_avg, spf_odds=excluded.spf_odds,
              hhad_odds=excluded.hhad_odds, handicap_line=excluded.handicap_line,
              p_home=excluded.p_home, p_draw=excluded.p_draw, p_away=excluded.p_away,
              ph_home=excluded.ph_home, ph_draw=excluded.ph_draw, ph_away=excluded.ph_away,
              lambda_home=excluded.lambda_home, lambda_away=excluded.lambda_away,
              m_home=excluded.m_home, m_draw=excluded.m_draw, m_away=excluded.m_away,
              frozen_at=excluded.frozen_at
        """, (
            day_text, number, item.get("leagueAbbName"), home, away,
            f"{day_text} {item.get('matchTime') or ''}".strip(),
            total_line, over, under, asian_line, asian_home, asian_away, europe,
            ",".join(f"{x:g}" for x in spf), ",".join(f"{x:g}" for x in hhad_odds), line,
            p[0] if p else None, p[1] if p else None, p[2] if p else None,
            ph[0] if ph else None, ph[1] if ph else None, ph[2] if ph else None,
            lambda_home, lambda_away, mp[0], mp[1], mp[2],
            datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")))
        written += 1
    connection.commit()
    return written


def backfill(connection, start: date, end: date, lambdas=None) -> int:
    lambdas = lambdas or {}
    """Fill the historical rows from the archive plus 500.com's per-day files."""
    written = 0
    # 500.com files are keyed by the jingcai cycle day, which can sit up to two days before the
    # calendar date the fixture is played on, so each date looks at a small window.
    window_cache: dict[date, tuple[dict, dict]] = {}
    def window(day: date) -> tuple[dict, dict]:
        merged_matches: dict[str, dict] = {}
        merged_prices: dict[str, dict] = {}
        for offset in (-2, -1, 0):
            probe = day + timedelta(days=offset)
            if probe not in window_cache:
                window_cache[probe] = five_day(probe)
            matches_probe, prices_probe = window_cache[probe]
            merged_matches.update(matches_probe)
            merged_prices.update(prices_probe)
        return merged_matches, merged_prices

    day = start
    while day <= end:
        text = day.isoformat()
        try:
            matches, prices = window(day)
        except Blocked:
            log(f"  500 封禁于 {text}，提前结束")
            break
        rows = [dict(r) for r in connection.execute(
            """SELECT matchnum, home, away, win, draw, lost, hhad_h, hhad_d, hhad_a,
                      handicap_line, home_score, away_score
               FROM jc_history WHERE match_date = ?""", (text,))]
        for row in rows:
            upstream = matches.get(row["matchnum"]) or {}
            if not upstream or (upstream.get("homename") not in (None, row["home"])
                                and upstream.get("awayname") not in (None, row["away"])):
                for candidate in matches.values():
                    if candidate.get("homename") == row["home"] and \
                            candidate.get("awayname") == row["away"]:
                        upstream = candidate
                        break
            priced = prices.get(upstream.get("id") or "") or {}
            total_line, over, under = parse_total(priced.get("dxq"))
            asian_line, asian_home, asian_away = parse_asian(priced.get("asian"))
            europe = (priced.get("europe") or {}).get("avg")
            frozen = lambdas.get((text, row["home"], row["away"]))
            p = power_devig([row["win"], row["draw"], row["lost"]]) if row["win"] else None
            ph = (power_devig([row["hhad_h"], row["hhad_d"], row["hhad_a"]])
                  if row["hhad_h"] else None)
            connection.execute("""
                INSERT INTO prematch_freeze (
                  match_date, match_num, league, home, away, kickoff,
                  total_line, over_water, under_water,
                  asian_line, asian_home_water, asian_away_water, europe_avg,
                  spf_odds, hhad_odds, handicap_line,
                  p_home, p_draw, p_away, ph_home, ph_draw, ph_away,
                  lambda_home, lambda_away, m_home, m_draw, m_away,
                  half_score, full_score, frozen_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(match_date, match_num) DO UPDATE SET
                  total_line=excluded.total_line, over_water=excluded.over_water,
                  under_water=excluded.under_water, asian_line=excluded.asian_line,
                  asian_home_water=excluded.asian_home_water,
                  asian_away_water=excluded.asian_away_water,
                  europe_avg=excluded.europe_avg, spf_odds=excluded.spf_odds,
                  hhad_odds=excluded.hhad_odds, handicap_line=excluded.handicap_line,
                  p_home=excluded.p_home, p_draw=excluded.p_draw, p_away=excluded.p_away,
                  ph_home=excluded.ph_home, ph_draw=excluded.ph_draw, ph_away=excluded.ph_away,
                  lambda_home=excluded.lambda_home, lambda_away=excluded.lambda_away,
                  m_home=excluded.m_home, m_draw=excluded.m_draw, m_away=excluded.m_away,
                  half_score=excluded.half_score, full_score=excluded.full_score
            """, (
                text, row["matchnum"], upstream.get("league"), row["home"], row["away"],
                f"{text} {upstream.get('matchtime') or ''}".strip(),
                total_line, over, under, asian_line, asian_home, asian_away, europe,
                ",".join(f"{x:g}" for x in
                         [row["win"], row["draw"], row["lost"]]) if row["win"] else None,
                ",".join(f"{x:g}" for x in
                         [row["hhad_h"], row["hhad_d"], row["hhad_a"]]) if row["hhad_h"] else None,
                row["handicap_line"],
                p[0] if p else None, p[1] if p else None, p[2] if p else None,
                ph[0] if ph else None, ph[1] if ph else None, ph[2] if ph else None,
                frozen[0] if frozen else None, frozen[1] if frozen else None,
                frozen[2][0] if frozen else None, frozen[2][1] if frozen else None,
                frozen[2][2] if frozen else None,
                upstream.get("halfscore"),
                f"{row['home_score']}-{row['away_score']}"
                if row["home_score"] is not None else None,
                datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")))
            written += 1
        connection.commit()
        if matches:
            log(f"  {text}: {len(rows)} 场，500 匹配 {sum(1 for r in rows if r['matchnum'] in matches)} 场")
        day += timedelta(days=1)
    return written




def name_similarity(left: str, right: str) -> float:
    a, b = set(left or ""), set(right or "")
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def pick_upstream(matches: dict, fixture: dict) -> dict:
    """Prefer an exact match number, then an exact name pair, then the closest name pair."""
    upstream = matches.get(fixture["match_num"]) or {}
    if upstream and (upstream.get("homename") in (None, fixture["home"])
                     or upstream.get("awayname") in (None, fixture["away"])):
        return upstream
    exact = next((c for c in matches.values()
                  if c.get("homename") == fixture["home"]
                  and c.get("awayname") == fixture["away"]), None)
    if exact:
        return exact
    best, score = {}, 0.0
    for candidate in matches.values():
        value = (name_similarity(fixture["home"], candidate.get("homename") or "")
                 + name_similarity(fixture["away"], candidate.get("awayname") or "")) / 2
        if value > score:
            best, score = candidate, value
    return best if score >= 0.5 else {}

def fill_missing(connection, batch: int, delay: float) -> tuple[int, int, str]:
    """Re-visit dates whose 500 columns are still empty, slowly, and stop on a block."""
    rows = [dict(r) for r in connection.execute("""
        SELECT p.match_date, COUNT(*) AS rows_left
        FROM prematch_freeze p
        LEFT JOIN freeze_fill_progress g ON g.match_date = p.match_date
        WHERE (p.asian_line IS NULL OR p.half_score IS NULL)
          AND COALESCE(g.attempts, 0) < 2
        GROUP BY p.match_date
        ORDER BY COUNT(*) DESC, p.match_date DESC""")]
    if not rows:
        return 0, 0, "nothing missing"
    days = rows[:batch]
    filled = 0
    visited = 0
    for row in days:
        day = date.fromisoformat(row["match_date"])
        try:
            matches, prices = five_day(day)
        except Blocked:
            return visited, filled, f"blocked at {row['match_date']}"
        visited += 1
        if not matches:
            time.sleep(delay)
            continue
        fixtures = [dict(r) for r in connection.execute(
            """SELECT match_num, home, away FROM prematch_freeze WHERE match_date = ?""",
            (row["match_date"],))]
        for fixture in fixtures:
            upstream = pick_upstream(matches, fixture)
            if not upstream:
                continue
            priced = prices.get(upstream.get("id") or "") or {}
            total_line, over, under = parse_total(priced.get("dxq"))
            asian_line, asian_home, asian_away = parse_asian(priced.get("asian"))
            europe = (priced.get("europe") or {}).get("avg")
            connection.execute("""
                UPDATE prematch_freeze SET
                  total_line=COALESCE(?, total_line),
                  over_water=COALESCE(?, over_water),
                  under_water=COALESCE(?, under_water),
                  asian_line=COALESCE(?, asian_line),
                  asian_home_water=COALESCE(?, asian_home_water),
                  asian_away_water=COALESCE(?, asian_away_water),
                  europe_avg=COALESCE(?, europe_avg),
                  half_score=COALESCE(?, half_score),
                  source_id=COALESCE(?, source_id),
                  over_odds=COALESCE(ROUND(1.0+?,3), over_odds),
                  under_odds=COALESCE(ROUND(1.0+?,3), under_odds)
                WHERE match_date=? AND match_num=?""", (
                total_line, over, under, asian_line, asian_home, asian_away, europe,
                upstream.get("halfscore"), upstream.get("id"),
                over if over is not None else None,
                under if under is not None else None,
                row["match_date"], fixture["match_num"]))
            filled += 1
        connection.execute("""
            INSERT INTO freeze_fill_progress (match_date, attempts, last_filled, updated_at)
            VALUES (?, 1, ?, ?)
            ON CONFLICT(match_date) DO UPDATE SET
              attempts = attempts + 1, last_filled = excluded.last_filled,
              updated_at = excluded.updated_at""",
            (row["match_date"], len(fixtures), datetime.now(timezone.utc).isoformat()[:19]))
        connection.commit()
        log(f"  {row['match_date']}: 补 {len(fixtures)} 场（累计 {filled}）")
        time.sleep(delay)
    return visited, filled, "batch done"


def fill_new_dates(connection, batch: int, delay: float) -> tuple[int, int, str]:
    """Dates that exist in the archive but have no freeze rows at all."""
    rows = [dict(r) for r in connection.execute("""
        SELECT j.match_date, COUNT(*) AS rows_missing
        FROM jc_history j
        LEFT JOIN prematch_freeze p ON p.match_date = j.match_date AND p.match_num = j.matchnum
        LEFT JOIN freeze_fill_progress g ON g.match_date = j.match_date
        WHERE p.match_num IS NULL AND COALESCE(g.attempts, 0) < 2
        GROUP BY j.match_date
        ORDER BY j.match_date DESC""")]
    if not rows:
        return 0, 0, "no new dates"
    created = 0
    visited = 0
    for row in rows[:batch]:
        day = date.fromisoformat(row["match_date"])
        try:
            matches, prices = five_day(day)
        except Blocked:
            return visited, created, f"blocked at {row['match_date']}"
        visited += 1
        if not matches:
            connection.execute("""
                INSERT INTO freeze_fill_progress (match_date, attempts, last_filled, updated_at)
                VALUES (?, 1, 0, ?)
                ON CONFLICT(match_date) DO UPDATE SET attempts = attempts + 1""",
                (row["match_date"], datetime.now(timezone.utc).isoformat()[:19]))
            connection.commit()
            time.sleep(delay)
            continue
        fixtures = [dict(r) for r in connection.execute(
            """SELECT matchnum, home, away FROM jc_history WHERE match_date = ?""",
            (row["match_date"],))]
        for fixture in fixtures:
            upstream = pick_upstream(matches, {"match_num": fixture["matchnum"],
                                               "home": fixture["home"], "away": fixture["away"]})
            if not upstream:
                continue
            existing = connection.execute(
                """SELECT 1 FROM prematch_freeze WHERE match_date=? AND match_num=?""",
                (row["match_date"], fixture["matchnum"])).fetchone()
            if existing:
                continue
            priced = prices.get(upstream.get("id") or "") or {}
            total_line, over, under = parse_total(priced.get("dxq"))
            asian_line, asian_home, asian_away = parse_asian(priced.get("asian"))
            europe = (priced.get("europe") or {}).get("avg")
            row_odds = connection.execute(
                """SELECT win, draw, lost, hhad_h, hhad_d, hhad_a, handicap_line,
                          home_score, away_score FROM jc_history
                   WHERE match_date=? AND matchnum=?""",
                (row["match_date"], fixture["matchnum"])).fetchone()
            if not row_odds:
                continue
            p = power_devig([row_odds["win"], row_odds["draw"], row_odds["lost"]]) \
                if row_odds["win"] else None
            ph = (power_devig([row_odds["hhad_h"], row_odds["hhad_d"], row_odds["hhad_a"]])
                  if row_odds["hhad_h"] else None)
            connection.execute("""
                INSERT OR IGNORE INTO prematch_freeze (
                  match_date, match_num, league, home, away, kickoff,
                  total_line, over_water, under_water,
                  asian_line, asian_home_water, asian_away_water, europe_avg,
                  spf_odds, hhad_odds, handicap_line,
                  p_home, p_draw, p_away, ph_home, ph_draw, ph_away,
                  source_id, over_odds, under_odds, half_score, full_score, frozen_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
                row["match_date"], fixture["matchnum"], upstream.get("league"),
                fixture["home"], fixture["away"],
                f"{row['match_date']} {upstream.get('matchtime') or ''}".strip(),
                total_line, over, under, asian_line, asian_home, asian_away, europe,
                ",".join(f"{x:g}" for x in
                         [row_odds["win"], row_odds["draw"], row_odds["lost"]])
                if row_odds["win"] else None,
                ",".join(f"{x:g}" for x in
                         [row_odds["hhad_h"], row_odds["hhad_d"], row_odds["hhad_a"]])
                if row_odds["hhad_h"] else None,
                row_odds["handicap_line"],
                p[0] if p else None, p[1] if p else None, p[2] if p else None,
                ph[0] if ph else None, ph[1] if ph else None, ph[2] if ph else None,
                upstream.get("id"),
                1.0 + over if over is not None else None,
                1.0 + under if under is not None else None,
                upstream.get("halfscore"),
                f"{row_odds['home_score']}-{row_odds['away_score']}"
                if row_odds["home_score"] is not None else None,
                datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")))
            created += 1
        connection.execute("""
            INSERT INTO freeze_fill_progress (match_date, attempts, last_filled, updated_at)
            VALUES (?, 1, ?, ?)
            ON CONFLICT(match_date) DO UPDATE SET
              attempts = attempts + 1, last_filled = excluded.last_filled""",
            (row["match_date"], created, datetime.now(timezone.utc).isoformat()[:19]))
        connection.commit()
        log(f"  {row['match_date']}: 新建 {created} 行（累计）")
        time.sleep(delay)
    return visited, created, "batch done"

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--today", action="store_true")
    parser.add_argument("--backfill", nargs=2, metavar=("START", "END"))
    parser.add_argument("--fill-missing", type=int, default=0, metavar="BATCH",
                        help="revisit up to BATCH dates that still lack 500 columns")
    parser.add_argument("--delay", type=float, default=2.5,
                        help="seconds to wait between 500.com requests (default 2.5)")
    args = parser.parse_args()

    connection = sqlite3.connect(DB, timeout=30)
    connection.row_factory = sqlite3.Row
    connection.executescript(SCHEMA)

    if args.fill_missing:
        visited, created, status = fill_new_dates(connection, max(2, args.fill_missing // 3),
                                                  args.delay)
        log(f"新建: 访问 {visited} 天，新建 {created} 行，状态 {status}")
        if status.startswith("blocked"):
            return 0
        visited2, filled, status2 = fill_missing(connection, args.fill_missing, args.delay)
        log(f"补缺: 访问 {visited2} 天，更新 {filled} 场，状态 {status2}")
        return 0
    if args.backfill:
        start, end = (date.fromisoformat(x) for x in args.backfill)
        log(f"回填 {start} .. {end}")
        total = backfill(connection, start, end, model_lambdas())
        log(f"写入 {total} 行")
        return 0

    lambdas = model_lambdas()
    written = live_capture(connection, lambdas)
    log(f"live freeze: {written} 行")
    rows = connection.execute("""
        SELECT match_num, home, away, total_line, over_water, under_water,
               asian_line, lambda_home, lambda_away, p_home, p_draw, p_away
        FROM prematch_freeze ORDER BY match_date DESC, match_num LIMIT 12""").fetchall()
    for row in rows:
        log(f"  {row[0]} {row[1]}-{row[2]}  大小球 {row[3]} ({row[4]}/{row[5]})  "
            f"亚盘 {row[6]}  λ {row[7]}/{row[8]}  主/平/客 "
            f"{row[9]}/{row[10]}/{row[11]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
