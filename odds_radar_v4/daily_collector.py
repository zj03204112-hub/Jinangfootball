#!/usr/bin/env python3
"""Daily quota-bounded Tipsme fixture + odds collector for Odds Radar V4.

One fixture-list request (bonus quota) plus at most MAX_ODDS_REQUESTS
ordinary requests. Raw provider payloads are preserved; missing values are
never synthesized. This is a daily snapshot collector, not hourly polling.
"""
from __future__ import annotations
import datetime as dt
import json, os, sys, time, urllib.error, urllib.parse, urllib.request
from pathlib import Path

BASE = "https://api.tipsme.hk/v1/football"
MAX_ODDS_REQUESTS = int(os.getenv("MAX_ODDS_REQUESTS", "25"))
TZ_MINUTES = int(os.getenv("FIXTURE_TZ_MINUTES", "540"))  # Japan time
OUT = Path(os.getenv("OUTPUT_DIR", "odds_radar_v4/data/auto"))
KEY = os.getenv("TIPSME_API_KEY")

def get(path: str):
    req = urllib.request.Request(
        BASE + path,
        headers={"Authorization": f"Bearer {KEY}", "Accept": "application/json",
                 "Accept-Language": "zh-CN", "User-Agent": "OddsRadarV4-DailyCollector/1.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        body = resp.read().decode("utf-8")
        headers = {k:v for k,v in resp.headers.items()
                   if k.lower().startswith(("x-quota-", "x-matches-bonus-", "x-ratelimit-", "retry-after"))}
        return resp.status, json.loads(body), headers

def rows(payload):
    if isinstance(payload, list): return payload
    if isinstance(payload, dict):
        for key in ("data", "matches", "items", "results"):
            val = payload.get(key)
            if isinstance(val, list): return val
    return []

def main():
    if not KEY:
        print("TIPSME_API_KEY missing; no requests made.", file=sys.stderr); return 2
    now = dt.datetime.now(dt.timezone(dt.timedelta(minutes=TZ_MINUTES)))
    day = now.date().isoformat()
    OUT.mkdir(parents=True, exist_ok=True)
    fixture_path = OUT / f"fixtures_{day}.json"
    odds_path = OUT / f"odds_{day}.jsonl"
    query = urllib.parse.urlencode({"date": day, "tz": TZ_MINUTES, "page": 1, "pageSize": 400, "locale": "zh-CN"})
    status, fixture_payload, fixture_headers = get("/matches?" + query)
    if status != 200: raise RuntimeError(f"fixtures HTTP {status}")
    fixtures = rows(fixture_payload)
    # Keep scheduled/live fixtures only; preserve source records as received.
    selected = []
    for item in fixtures:
        if not isinstance(item, dict): continue
        state = str(item.get("status", "")).lower()
        if state in ("scheduled", "live", "inplay", "in_play", ""):
            mid = item.get("id", item.get("matchId"))
            if mid is not None: selected.append(item)
    selected.sort(key=lambda x: str(x.get("kickoffUtc", x.get("kickoff", ""))))
    # Prefer upcoming fixtures first; cap at the daily ordinary request budget.
    selected = selected[:MAX_ODDS_REQUESTS]
    fixture_record = {
        "source":"tipsme", "record_type":"daily_fixtures", "date":day,
        "timezone_offset_minutes":TZ_MINUTES, "fetched_at_utc":dt.datetime.now(dt.timezone.utc).isoformat(),
        "http_status":status, "quota_headers":fixture_headers,
        "fixture_count_returned":len(fixtures), "odds_requests_planned":len(selected),
        "raw":fixture_payload
    }
    fixture_path.write_text(json.dumps(fixture_record, ensure_ascii=False, separators=(",",":"))+"\n", encoding="utf-8")
    existing = set()
    if odds_path.exists():
        for line in odds_path.read_text(encoding="utf-8").splitlines():
            try:
                rec=json.loads(line); existing.add((str(rec.get("match_id")), rec.get("date")))
            except Exception: pass
    success=0; failed=0; skipped=0
    with odds_path.open("a", encoding="utf-8") as out:
        for fixture in selected:
            mid = fixture.get("id", fixture.get("matchId"))
            if (str(mid), day) in existing:
                skipped += 1; continue
            fetched = dt.datetime.now(dt.timezone.utc).isoformat()
            try:
                code, payload, headers = get(f"/matches/{int(mid)}/odds?locale=zh-CN")
                rec={"source":"tipsme","record_type":"match_odds","date":day,"match_id":int(mid),
                     "match_meta":fixture,"fetched_at_utc":fetched,"http_status":code,
                     "quota_headers":headers,"raw":payload}
                out.write(json.dumps(rec,ensure_ascii=False,separators=(",",":"))+"\n"); out.flush()
                success += 1
            except urllib.error.HTTPError as exc:
                body=exc.read().decode("utf-8",errors="replace")
                rec={"source":"tipsme","record_type":"match_odds_error","date":day,"match_id":int(mid),
                     "match_meta":fixture,"fetched_at_utc":fetched,"http_status":exc.code,
                     "error":body[:1200]}
                out.write(json.dumps(rec,ensure_ascii=False,separators=(",",":"))+"\n"); out.flush()
                failed += 1
                if exc.code == 429: break
            except Exception as exc:
                rec={"source":"tipsme","record_type":"match_odds_error","date":day,"match_id":int(mid),
                     "match_meta":fixture,"fetched_at_utc":fetched,"error":str(exc)}
                out.write(json.dumps(rec,ensure_ascii=False,separators=(",",":"))+"\n"); out.flush()
                failed += 1
            time.sleep(1.1)
    summary={"date":day,"fixtures_returned":len(fixtures),"scheduled_or_live":len(selected),
             "odds_requests_succeeded":success,"failed":failed,"skipped_existing":skipped,
             "ordinary_request_cap":MAX_ODDS_REQUESTS,"fixtures_file":str(fixture_path),"odds_file":str(odds_path)}
    (OUT/f"summary_{day}.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(summary,ensure_ascii=False,indent=2))
    return 0 if success or not selected else 1

if __name__=="__main__": raise SystemExit(main())
