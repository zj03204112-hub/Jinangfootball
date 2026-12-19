#!/usr/bin/env python3
"""Quota-bounded daily Tipsme collector. Raw responses are preserved."""
from __future__ import annotations
import datetime as dt, json, os, sys, time, urllib.error, urllib.parse, urllib.request
from pathlib import Path
from odds_radar_v4 import sporttery_jc_adapter
from odds_radar_v4 import beidan_official_scraper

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

def lottery_types(x):
    """Return only classifications proven by an official-site one-to-one mapping.

    Tipsme/provider lottery hints are retained in the raw payload for auditing,
    but are not accepted as proof that a fixture is JJC or Beidan.
    """
    values=x.get("official_lottery_types") or []
    if isinstance(values,str): values=[values]
    allowed={"竞彩","北单"}
    return sorted({str(v).strip() for v in values if str(v).strip() in allowed})

def fixture_meta(x):
    comp=x.get("competition") or {}
    home=x.get("home") or {}
    away=x.get("away") or {}
    return {"match_id":str(x.get("id")),"league":comp.get("name") or comp.get("nameOriginal") or "联赛名称待补",
            "kickoff":x.get("kickoffUtc") or "","home":home.get("name") or home.get("nameOriginal") or "主队名称待补",
            "away":away.get("name") or away.get("nameOriginal") or "客队名称待补","status":x.get("status"),
            "isHkjc":x.get("isHkjc"),"official_lottery_types":lottery_types(x),"lottery_types":lottery_types(x),
            "lottery_code":x.get("lottery_code") or x.get("lotteryCode") or "",
            "jc_num":x.get("jc_num") or x.get("jcNum") or "",
            "bd_num":x.get("bd_num") or x.get("bdNum") or x.get("beidan_num") or "",
            "sporttery_match_num":x.get("sporttery_match_num") or "",
            "sporttery_match_id":x.get("sporttery_match_id") or "",
            "lottery_source":x.get("lottery_source") or "",
            "source":"Tipsme","source_match_id":x.get("id")}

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
    provider_fixtures=data_rows(fixture_payload)
    # Supplement Tipsme fixtures with the official Sporttery JJC schedule.
    # The official feed is independent of the Tipsme quota. If it fails, keep
    # collecting no unclassified matches rather than guessing from league/HKJC.
    sporttery_error=""
    try:
        sporttery_jc_fixtures=sporttery_jc_adapter.fetch_fixtures()
    except Exception as exc:
        sporttery_jc_fixtures=[]
        sporttery_error=str(exc)
    beidan_error=""
    try:
        beidan_snapshot=beidan_official_scraper.collect()
    except Exception as exc:
        beidan_snapshot={"source":"bjlot.com.cn","pages_fetched":0,"candidates":[],"confirmed_count":0}
        beidan_error=str(exc)
    fixtures=[dict(x) for x in provider_fixtures if isinstance(x,dict)]
    jc_mappings,jc_ambiguous=sporttery_jc_adapter.map_to_tipsme(fixtures,sporttery_jc_fixtures)
    for x in fixtures:
        official=jc_mappings.get(str(x.get("id")))
        if official:
            x["official_lottery_types"]=["竞彩"]
            x["lottery_code"]=official["lottery_code"]
            x["sporttery_match_num"]=official["lottery_code"]
            x["sporttery_match_id"]=official["sporttery_match_id"]
            x["lottery_source"]="sporttery.cn"
            x["sporttery_official_fixture"]=official
    # Odds collection scope is ALL upcoming/live provider fixtures, independent
    # of official lottery classification. JJC/Beidan labels remain fail-closed
    # and are used only for the separate official filters in the website.
    eligible=[]
    for x in fixtures:
        if str(x.get("status","")).lower() not in ("scheduled","live","ns","not_started","not started","tbd"):
            continue
        if x.get("id") is None: continue
        eligible.append(x)
    eligible.sort(key=lambda x:str(x.get("kickoffUtc","")))
    odds_path=OUT/f"odds_{day}.jsonl"
    already_requested=set()
    requests_used=0
    if odds_path.exists():
        for line in odds_path.read_text(encoding="utf-8").splitlines():
            try:
                rec=json.loads(line)
                if rec.get("record_type") in ("match_odds","match_odds_error"):
                    already_requested.add(str(rec.get("match_id")))
                    requests_used+=1
            except Exception: pass
    remaining=max(0,LIMIT-requests_used)
    skipped=sum(1 for x in eligible if str(x.get("id")) in already_requested)
    chosen=[x for x in eligible if str(x.get("id")) not in already_requested][:remaining]
    records=[]; success=failed=0
    with odds_path.open("a",encoding="utf-8") as f:
        for fixture in chosen:
            mid=str(fixture["id"])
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
    # Keep the provider fixture payload intact for schema auditing and future official lottery-ID mapping.
    # Do not infer JJC/Beidan membership from HKJC flags, league names, or bookmaker coverage.
    matches=[fixture_meta(x) for x in fixtures if isinstance(x,dict) and x.get("id") is not None]
    fixture_dicts=[x for x in fixtures if isinstance(x,dict)]
    fixture_field_keys=sorted({key for row in fixture_dicts for key in row.keys()})
    lottery_field_presence={key:sum(1 for row in fixture_dicts if row.get(key) not in (None, "", [], {}))
        for key in ("lottery_types","lotteryTypes","jc_num","jcNum","jingcai_code","jingcaiCode",
                    "sporttery_match_num","bd_num","bdNum","beidan_num","beidanNum","beidan_code",
                    "beidanCode","lottery_code","lotteryCode","isHkjc")}
    bundle={"source":"tipsme","record_type":"daily_bundle","date":day,"fetched_at_utc":dt.datetime.now(dt.timezone.utc).isoformat(),
            "fixture_http_status":code,"fixture_quota_headers":fixture_headers,"fixtures_count":len(fixtures),
            "sporttery_jc_fixtures_returned":len(sporttery_jc_fixtures),
            "sporttery_jc_matched":len(jc_mappings),"sporttery_jc_ambiguous_tipsme_ids":jc_ambiguous,
            "sporttery_jc_fetch_error":sporttery_error,
            "sporttery_jc_fixtures":sporttery_jc_fixtures,
            "beidan_official_site":beidan_snapshot,
            "beidan_official_site_error":beidan_error,
            "lottery_field_presence":lottery_field_presence,"fixture_field_keys":fixture_field_keys,
            "fixture_payload_raw":fixture_payload,"matches":matches,"records":all_records}
    write_json(OUT/"latest_bundle.json",bundle)
    write_json(OUT/f"summary_{day}.json",{"date":day,"fixtures_returned":len(fixtures),
        "sporttery_jc_fixtures_returned":len(sporttery_jc_fixtures),"sporttery_jc_matched":len(jc_mappings),
        "sporttery_jc_ambiguous":len(jc_ambiguous),"sporttery_jc_fetch_error":sporttery_error,
        "beidan_pages_fetched":beidan_snapshot.get("pages_fetched",0),
        "beidan_candidates":len(beidan_snapshot.get("candidates",[])),
        "beidan_confirmed":beidan_snapshot.get("confirmed_count",0),
        "beidan_fetch_error":beidan_error,
        "odds_fixtures_in_scope":len(eligible),"official_lottery_fixtures_in_scope":sum(1 for x in eligible if lottery_types(x)),"scheduled_live":len(eligible),
        "odds_requests_used_before_run":requests_used,"odds_requests_remaining_at_start":remaining,
        "odds_requests_selected":len(chosen),"odds_requests_succeeded_this_run":success,"failed_this_run":failed,
        "skipped_existing":skipped,"ordinary_request_cap":LIMIT,"bundle":"odds_radar_v4/data/auto/latest_bundle.json"})
    print(json.dumps({"date":day,"fixtures":len(fixtures),"sporttery_jc_fixtures":len(sporttery_jc_fixtures),
        "sporttery_jc_matched":len(jc_mappings),"odds_fixtures_in_scope":len(eligible),
        "official_lottery_fixtures_in_scope":sum(1 for x in eligible if lottery_types(x)),
        "odds_requests_used_before_run":requests_used,"odds_requests_remaining_at_start":remaining,
        "success":success,"failed":failed,"sporttery_error":sporttery_error,
        "beidan_pages_fetched":beidan_snapshot.get("pages_fetched",0),
        "beidan_candidates":len(beidan_snapshot.get("candidates",[])),
        "beidan_confirmed":beidan_snapshot.get("confirmed_count",0),"beidan_error":beidan_error,
        "skipped_existing":skipped,"bundle":"odds_radar_v4/data/auto/latest_bundle.json"},ensure_ascii=False,indent=2))
    return 0
if __name__=="__main__": raise SystemExit(main())
