#!/usr/bin/env python3
"""Read-only adapter for the official Sporttery China football fixture feed.

Only explicitly numbered JJC fixtures are returned. Matching to Tipsme is
conservative: exact normalized home/away names and kickoff within 90 minutes.
No fuzzy team-name substitution is performed.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import urllib.request

URL = "https://webapi.sporttery.cn/gateway/jc/football/getMatchListV1.qry?clientCode=3001"
USER_AGENT = "OddsRadarV4-SportteryAdapter/1.0"


def _name(value):
    value = str(value or "").strip().lower()
    return re.sub(r"[\s\u3000·・.．,，:：'’‘\u2019\u2018()（）\[\]【】_-]+", "", value)


def _kickoff(match):
    date = str(match.get("matchDate") or "").strip()
    clock = str(match.get("matchTime") or "").strip()
    if not date or not clock:
        return None
    try:
        local = dt.datetime.fromisoformat(f"{date}T{clock}")
        return local.replace(tzinfo=dt.timezone(dt.timedelta(hours=8))).astimezone(dt.timezone.utc)
    except ValueError:
        return None


def parse_payload(payload):
    """Parse the published getMatchListV1.qry response shape."""
    value = payload.get("value") if isinstance(payload, dict) else None
    groups = value.get("matchInfoList", []) if isinstance(value, dict) else []
    out = []
    for group in groups if isinstance(groups, list) else []:
        if not isinstance(group, dict):
            continue
        children = group.get("subMatchList") or []
        for item in children if isinstance(children, list) else []:
            if not isinstance(item, dict):
                continue
            code = str(item.get("matchNum") or "").strip()
            mid = item.get("matchId")
            home = str(item.get("homeTeamAllName") or "").strip()
            away = str(item.get("awayTeamAllName") or "").strip()
            kickoff = _kickoff(item)
            if not code or not re.fullmatch(r"周[一二三四五六日天]\\d{3}", code):
                continue
            if mid is None or not home or not away or kickoff is None:
                continue
            out.append({
                "lottery_type": "竞彩",
                "lottery_code": code,
                "sporttery_match_id": str(mid),
                "home": home,
                "away": away,
                "league": str(item.get("leagueAllName") or "").strip(),
                "kickoff_utc": kickoff.isoformat(),
                "source": "sporttery.cn",
            })
    return out


def fetch_fixtures(timeout=20):
    request = urllib.request.Request(URL, headers={
        "Accept": "application/json",
        "User-Agent": USER_AGENT,
        "Referer": "https://www.sporttery.cn/",
    })
    with urllib.request.urlopen(request, timeout=timeout) as response:
        if response.status != 200:
            raise RuntimeError(f"Sporttery fixture HTTP {response.status}")
        return parse_payload(json.loads(response.read().decode("utf-8")))


def map_to_tipsme(tipsme_fixtures, sporttery_fixtures, tolerance_minutes=90):
    """Return unique exact mappings only; ambiguous matches are rejected."""
    indexed = {}
    for official in sporttery_fixtures:
        key = (_name(official.get("home")), _name(official.get("away")))
        indexed.setdefault(key, []).append(official)

    mappings = {}
    ambiguous = []
    for fixture in tipsme_fixtures:
        home = (fixture.get("home") or {}).get("name") or (fixture.get("home") or {}).get("nameOriginal")
        away = (fixture.get("away") or {}).get("name") or (fixture.get("away") or {}).get("nameOriginal")
        kickoff_raw = fixture.get("kickoffUtc")
        if not home or not away or not kickoff_raw:
            continue
        try:
            kickoff = dt.datetime.fromisoformat(str(kickoff_raw).replace("Z", "+00:00"))
            if kickoff.tzinfo is None:
                kickoff = kickoff.replace(tzinfo=dt.timezone.utc)
        except ValueError:
            continue
        candidates = indexed.get((_name(home), _name(away)), [])
        candidates = [x for x in candidates if abs((dt.datetime.fromisoformat(x["kickoff_utc"]) - kickoff.astimezone(dt.timezone.utc)).total_seconds()) <= tolerance_minutes * 60]
        if len(candidates) == 1:
            mappings[str(fixture.get("id"))] = candidates[0]
        elif len(candidates) > 1:
            ambiguous.append(str(fixture.get("id")))
    return mappings, ambiguous
