#!/usr/bin/env python3
"""Quota-bounded daily Tipsme collector. Raw responses are preserved."""
from __future__ import annotations
import datetime as dt, json, os, sys, time, urllib.error, urllib.parse, urllib.request
from pathlib import Path

BASE="https://api.tipsme.hk/v1/football"
KEY=os.getenv("TIPSME_API_KEY")
LIMIT=int(os.getenv("MAX_ODDS_REQUESTS","25"))
TZ=int(os.getenv("FIXTURE_TZ_MINUTES","540"))
OUT=Path("odds_radar_v4/data/auto")

def get(path):
    req=urllib.request.Request(BASE+path,headers={"Authorization":f"Bearer {KEY}","Accept":"application/json","Accept-Language":"zh-CN","User-Agent":"OddsRadarV4-DailyCollector/1.1"})
    with urllib.request.urlopen(req,timeout=30) as r:
        return r.status,json.loads(r.read().decode("utf-8")),{k:v for k,v in r.headers.items() if k.lower().startswith(("x-quota-","x-matches-bonus-","x-ratelimit-","retry-after"))}

def data_rows(payload):
    value=payload.get("data",[]) if isinstance(payload,dict) else payload
    return value if isinstance(value,list) else []

def fixture_meta(x):
    comp=x.get("competition") or {}
    home=x.get("home") or {}
    away=x.get("away") or {}
    return {"match_id":str(x.get("id")),"league":comp.get("name") or comp.get("nameOriginal") or "联赛名称待补",
            "kickoff":x.get("kickoffUtc") or "","home":home.get("name") or home.get("nameOriginal") or "主队名称待补",
            "away":away.get("name") or away.get("nameOriginal") or "客队名称待补","status":x.get("status"),
            "isHkjc":x.get("isHkjc"),"source":"Tipsme","source_match_id":x.get("id")}

def write_json(path,obj):
    tmp=path.with_suffix(path.suffix+".tmp")
    tmp.write_text(json.dumps(obj,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    tmp.replace(path)

def main():
    if not KEY: print("TIPSME_API_KEY missing; no requests made.",file=sys.stderr); return 2
    if not 0<=LIMIT<=25: print("MAX_ODDS_REQUESTS must be 0..25 on current Free quota.",file=sys.stderr); return 2
    now=dt.datetime.now(dt.timezone(dt.timedelta(minutes=TZ))); day=now.date().isoformat()
    OUT.mkdir(parents=True,exist_ok=True)
    query=urllib.parse.urlencode({"date":day,"tz":TZ,"page":1,"pageSize":400,"locale":"zh-CN"})
    code,fixture_payload,fixture_headers=get("/matches?"+query)
    if code!=200: raise RuntimeError(f"fixture HTTP {code}")
    fixtures=data_rows(fixture_payload)
    eligible=[]
    for x in fixtures:
        if not isinstance(x,dict): continue
        if str(x.get("status","")).lower() not in ("scheduled","live"): continue
        if x.get("id") is None: continue
        eligible.append(x)
    eligible.sort(key=lambda x:str(x.get("kickoffUtc","")))
    # Preserve all fixture rows; only query odds for the first LIMIT upcoming/live matches.
    chosen=eligible[:LIMIT]
    odds_path=OUT/f"odds_{day}.jsonl"
    existing=set()
    if odds_path.exists():
        for line in odds_path.read_text(encoding="utf-8").splitlines():
            try:
                rec=json.loads(line)
                if rec.get("record_type")=="match_odds" and rec.get("http_status")==200: existing.add(str(rec.get("match_id")))
            except Exception: pass
    records=[]; success=failed=skipped=0
    with odds_path.open("a",encoding="utf-8") as f:
        for fixture in chosen:
            mid=str(fixture["id"])
            if mid in existing: skipped+=1; continue
            fetched=dt.datetime.now(dt.timezone.utc).isoformat()
            try:
                status,payload,headers=get(f"/matches/{int(mid)}/odds?locale=zh-CN")
                rec={"source":"tipsme","record_type":"match_odds","date":day,"match_id":int(mid),
                     "match_meta":fixture_meta(fixture),"fetched_at_utc":fetched,"http_status":status,
                     "quota_headers":headers,"raw":payload}
                f.write(json.dumps(rec,ensure_ascii=False,separators=(",",":"))+"\n");f.flush()
                records.append(rec);success+=1
            except urllib.error.HTTPError as e:
                body=e.read().decode("utf-8",errors="replace")
                rec={"source":"tipsme","record_type":"match_odds_error","date":day,"match_id":int(mid),
                     "match_meta":fixture_meta(fixture),"fetched_at_utc":fetched,"http_status":e.code,"error":body[:1000]}
                f.write(json.dumps(rec,ensure_ascii=False,separators=(",",":"))+"\n");f.flush();failed+=1
                if e.code==429: break
            except Exception as e:
                rec={"source":"tipsme","record_type":"match_odds_error","date":day,"match_id":int(mid),
                     "match_meta":fixture_meta(fixture),"fetched_at_utc":fetched,"error":str(e)}
                f.write(json.dumps(rec,ensure_ascii=False,separators=(",",":"))+"\n");f.flush();failed+=1
            time.sleep(1.05)
    # Rebuild today's bundle from the append-only JSONL so reruns never lose earlier successes.
    all_records=[]
    if odds_path.exists():
        for line in odds_path.read_text(encoding="utf-8").splitlines():
            try: all_records.append(json.loads(line))
            except Exception: pass
    matches=[fixture_meta(x) for x in fixtures if isinstance(x,dict) and x.get("id") is not None]
    bundle={"source":"tipsme","record_type":"daily_bundle","date":day,"fetched_at_utc":dt.datetime.now(dt.timezone.utc).isoformat(),
            "fixture_http_status":code,"fixture_quota_headers":fixture_headers,"fixtures_count":len(fixtures),
            "matches":matches,"records":all_records}
    write_json(OUT/"latest_bundle.json",bundle)
    write_json(OUT/f"summary_{day}.json",{"date":day,"fixtures_returned":len(fixtures),"scheduled_live":len(eligible),
        "odds_requests_selected":len(chosen),"odds_requests_succeeded_this_run":success,"failed_this_run":failed,
        "skipped_existing":skipped,"ordinary_request_cap":LIMIT,"bundle":"odds_radar_v4/data/auto/latest_bundle.json"})
    print(json.dumps({"date":day,"fixtures":len(fixtures),"scheduled_live":len(eligible),"success":success,"failed":failed,
        "skipped_existing":skipped,"bundle":"odds_radar_v4/data/auto/latest_bundle.json"},ensure_ascii=False,indent=2))
    return 0
if __name__=="__main__": raise SystemExit(main())
