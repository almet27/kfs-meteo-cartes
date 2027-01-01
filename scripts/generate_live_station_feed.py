#!/usr/bin/env python3
"""Compact observed temperature/weather feed, independent of the 147 map renders."""
import argparse
import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path
import generate_station_maps as m

def stamp(p):
    try:
        t=datetime.fromisoformat(str(p.get("validity_time")).replace("Z","+00:00"))
        return t.astimezone(timezone.utc) if t.tzinfo else None
    except (ValueError,TypeError):
        return None

def bounded(p,key,lo,hi):
    v=m.as_number(p.get(key))
    return v if v is not None and lo<=v<=hi else None

def build(current,hourly,names,elevations,now):
    rows=[]; weather=[]; nowcast=[]; times=[]; gusts=[]; hour_rows=[]; gust10=[]; gust_candidates=[]
    for sid,(lon,lat,p) in current.items():
        t=stamp(p)
        if not t or not timedelta(0)<=now-t<=timedelta(minutes=90) or not (-5.8<=lon<=10 and 41.1<=lat<=51.6):
            continue
        ts=t.isoformat().replace("+00:00","Z")
        temp=m.kelvin(p.get("t"))
        label=next((str(p[k]).strip()[:40] for k in ("geo_nom","geo_nom_station","nom_usuel","nom_station","nom","name") if isinstance(p.get(k),str) and p[k].strip()),"")
        label=names.get(str(sid).zfill(8),label)
        if temp is not None and -55<=temp<=55:
            rows.append([round(lon,4),round(lat,4),temp,label[:40]])
            times.append(t)
        h=hourly.get(sid,(None,None,{}))[2]
        ht=stamp(h)
        rain=bounded(p,"rr_per",0,100); vis=bounded(p,"vv",0,100000); sun=bounded(p,"insolh",0,6)
        cloud=bounded(h,"n",0,8) if ht and timedelta(0)<=now-ht<=timedelta(hours=2) else None
        if any(v is not None for v in (rain,vis,sun,cloud)):
            weather.append([round(lon,5),round(lat,5),ts,rain,vis,sun,cloud,ht.isoformat().replace("+00:00","Z") if cloud is not None else None,sid])
        dew=m.kelvin(p.get("td")); rh=bounded(p,"u",0,100); wind=m.kmh(p.get("ff"))
        if temp is not None and dew is not None and dew>temp+.5: dew=None
        if rh is None and temp is not None and dew is not None:
            rh=round(min(100,max(0,100*math.exp(17.625*dew/(243.04+dew)-17.625*temp/(243.04+temp)))),1)
        if any(v is not None for v in (temp,dew,rh,wind)):
            nowcast.append([round(lon,5),round(lat,5),ts,elevations.get(str(sid).zfill(8)),temp,dew,rh,wind])
    # V2: raf10 is the rolling 10-minute maximum, sampled every 6 minutes.
    # Preserve the hourly maximum separately for records; no average wind substituted.
    for sid in set(hourly)|set(current):
        candidates=[]
        for sub,source in ((True,current),(False,hourly)):
            if sid not in source:continue
            lon,lat,p=source[sid]
            if not (-5.8<=lon<=10 and 41.1<=lat<=51.6):continue
            t=stamp(p)
            if not t or not timedelta(0)<=now-t<=timedelta(minutes=90):continue
            if sub:
                speed=m.kmh(p.get("raf10"));direction=m.wind_bearing(p.get("ddraf10"))
                if speed is None:speed=m.kmh(p.get("fxi10"));direction=m.wind_bearing(p.get("dxi10"))
            else:speed,direction=m.hourly_gust(p)
            if speed is None or not 0<=speed<=250:continue
            row=[round(lon,4),round(lat,4),speed,direction,names.get(str(sid).zfill(8),"")[:40],t.isoformat().replace("+00:00","Z")]
            candidates.append((t,sub,row));gust_candidates.append(row)
            if sub:gust10.append(row)
        if candidates:gusts.append(max(candidates,key=lambda v:(v[0],v[1]))[2])
    # True hourly measurements from the existing horaire packet, no extra calls.
    for sid,(lon,lat,p) in hourly.items():
        t=stamp(p)
        if not t or t.minute or t.second or t.microsecond or not timedelta(0)<=now-t<=timedelta(hours=3) or not (-5.8<=lon<=10 and 41.1<=lat<=51.6):
            continue
        temp=m.kelvin(p.get("t"))
        if temp is not None and not -55<=temp<=55:temp=None
        gust=m.hourly_gust(p)[0]
        if gust is not None and not 0<=gust<=250:gust=None
        rain=bounded(p,"rr1",0,400)
        if any(v is not None for v in (temp,gust,rain)):
            hour_rows.append([round(lon,4),round(lat,4),str(sid).zfill(8),t.isoformat().replace("+00:00","Z"),temp,gust,rain])
    if len(rows)<100: raise RuntimeError(f"Insufficient fresh temperature observations: {len(rows)}")
    return {"schema":1,"observation_utc":max(times).isoformat().replace("+00:00","Z"),"generated_utc":now.isoformat().replace("+00:00","Z"),"rows":rows,"web_weather_schema":1,"web_weather":weather,"web_nowcast_schema":1,"web_nowcast":nowcast,"web_gusts_schema":1,"web_gusts":gusts,"web_gusts_10m_schema":1,"web_gusts_10m":gust10,"web_gusts_recent_peaks":gust_candidates,"web_hourly_schema":1,"web_hourly":hour_rows}

def retain_recent_gusts(doc, previous, now):
    """Retain actual recent station measurements if a packet is missing or partial."""
    def valid(row):
        if not isinstance(row,list) or len(row)!=6 or not isinstance(row[4],str):
            return False
        t=stamp({"validity_time":row[5]})
        return (t is not None and timedelta(0)<=now-t<=timedelta(minutes=90)
                and isinstance(row[2],(int,float)) and math.isfinite(row[2]) and 0<=row[2]<=250)
    rows={}
    for r in doc["web_gusts"]:
        if not valid(r):continue
        key=tuple(r[:2])+(r[4],);old=rows.get(key)
        if old is None or stamp({"validity_time":r[5]})>stamp({"validity_time":old[5]}):rows[key]=r
    for r in previous.get("web_gusts",[]):
        if not valid(r) or not r[4]:
            continue
        key=tuple(r[:2])+(r[4],)
        old=rows.get(key)
        if old is None or stamp({"validity_time":r[5]})>stamp({"validity_time":old[5]}):
            rows[key]=r
    doc["web_gusts"]=list(rows.values())
    subrows={}
    for r in previous.get("web_gusts_10m",[])+doc.get("web_gusts_10m",[]):
        if not valid(r):continue
        key=tuple(r[:2])+(r[4],)
        if key not in subrows or stamp({"validity_time":r[5]})>=stamp({"validity_time":subrows[key][5]}):subrows[key]=r
    doc["web_gusts_10m"]=list(subrows.values())
    peaks={}
    for r in previous.get("web_gusts_recent_peaks",[])+previous.get("web_gusts",[])+doc.get("web_gusts_recent_peaks",[])+doc["web_gusts"]:
        if not valid(r):continue
        key=tuple(r[:2])+(r[4],)
        if key not in peaks or (r[2],r[5])>(peaks[key][2],peaks[key][5]):peaks[key]=r
    doc["web_gusts_recent_peaks"]=list(peaks.values())
    return doc

def retain_gust10_history(doc,previous,now):
    """Rolling one-hour history of genuine raf10 packets; null means missing."""
    history=previous.get("web_gust10_history") or {}
    points={}
    def accept(lon,lat,name,ts,v):
        t=stamp({"validity_time":ts})
        if not t or t.minute%6 or t.second or t.microsecond or not timedelta(0)<=now-t<=timedelta(minutes=66):return
        if not isinstance(v,(int,float)) or not math.isfinite(v) or not 0<=v<=250:return
        if not all(isinstance(x,(int,float)) and math.isfinite(x) for x in (lon,lat)):return
        points.setdefault((round(lon,4),round(lat,4),str(name)),{})[t]=v
    for r in history.get("stations",[]):
        if isinstance(r,list) and len(r)==4:
            for t,v in zip(history.get("times",[]),r[3]):accept(r[0],r[1],r[2],t,v)
    for r in doc.get("web_gusts_10m",[])+doc.get("_gust10_backfill",[]):
        if isinstance(r,list) and len(r)==6:accept(r[0],r[1],r[4],r[5],r[2])
    if points:
        last=max(max(p) for p in points.values())
        times=[last-timedelta(minutes=6*i) for i in range(10,-1,-1)]
        doc["web_gust10_history"]={"schema":1,"times":[t.isoformat().replace("+00:00","Z") for t in times],"stations":[[*key,[p.get(t) for t in times]] for key,p in points.items()]}
    else:doc["web_gust10_history"]={"schema":1,"times":[],"stations":[]}
    return doc

def retain_daily_gust_peaks(doc, previous, now):
    """Preserve measured subhourly maxima for the local calendar day."""
    from zoneinfo import ZoneInfo
    tz=ZoneInfo("Europe/Paris")
    local=now.astimezone(tz)
    midnight=local.replace(hour=0,minute=0,second=0,microsecond=0).astimezone(timezone.utc)
    peaks={}
    def accept(row):
        if not isinstance(row,list) or len(row)!=6:return
        t=stamp({"validity_time":row[5]})
        if not t or t<midnight+timedelta(minutes=10) or t>now:return
        if not all(isinstance(v,(int,float)) and math.isfinite(v) for v in row[:3]) or not 0<=row[2]<=250:return
        key=tuple(row[:2])+(row[4],)
        old=peaks.get(key)
        if old is None or row[2]>old[2] or (row[2]==old[2] and t<stamp({"validity_time":old[5]})):peaks[key]=row
    for row in previous.get("web_gusts_daily_peaks",[])+doc.get("web_gusts_10m",[])+doc.get("_gust10_backfill",[]):accept(row)
    hist=doc.get("web_gust10_history") or {}
    for lon,lat,name,vals in hist.get("stations",[]):
        for t,v in zip(hist.get("times",[]),vals):
            if v is not None:accept([lon,lat,v,None,name,t])
    doc["web_gusts_daily_peaks"]=list(peaks.values())
    return doc

def gust_gap_slot(previous,base,attempted):
    hist=previous.get("web_gust10_history") or {}
    times=hist.get("times") or []
    counts=[sum(1 for r in hist.get("stations",[]) if len(r)>3 and i<len(r[3]) and isinstance(r[3][i],(int,float))) for i in range(len(times))]
    observed={stamp({"validity_time":t}) for t,n in zip(times,counts) if n>=100}
    if not observed:return None
    # Backfill one missed slot, at most 36 minutes old, from the last successful packet.
    # Older history is still provided by the official hourly feed.
    last=max(observed);start=max(base-timedelta(minutes=36),last+timedelta(minutes=6))
    for k in range(6):
        t=start+timedelta(minutes=6*k)
        if t>=base:break
        if t not in observed and ("infrahoraire-6m",t) not in attempted:return t
    # A missing gap before a newer available packet also matters for record maxima.
    for k in range(6,0,-1):
        t=base-timedelta(minutes=6*k)
        if min(observed)<t and t not in observed and ("infrahoraire-6m",t) not in attempted:return t
    # A globally available packet may still be missing individual stations.
    # Retry a partial slot once, using the existing single backfill allowance.
    retried={stamp({"validity_time":t}) for t in previous.get("web_gust10_backfill_attempts",[])}
    active=[r for r in hist.get("stations",[]) if len(r)>3 and sum(isinstance(v,(int,float)) for v in r[3])>=2]
    choices=[]
    for i,ts in enumerate(times):
        t=stamp({"validity_time":ts})
        if not t or t>=base or base-t>timedelta(minutes=30) or t in retried or ("infrahoraire-6m",t) in attempted:continue
        missing=sum(i>=len(r[3]) or not isinstance(r[3][i],(int,float)) for r in active)
        if missing>=3:choices.append((missing,t))
    return max(choices)[1] if choices else None

def gust10_from_packet(data,names,now,requested):
    rows=[]
    for sid,(lon,lat,p) in data.items():
        t=stamp(p)
        if t!=requested or not timedelta(0)<=now-t<=timedelta(minutes=90) or not (-5.8<=lon<=10 and 41.1<=lat<=51.6):continue
        v=m.kmh(p.get("raf10"));direction=m.wind_bearing(p.get("ddraf10"))
        if v is None:v=m.kmh(p.get("fxi10"));direction=m.wind_bearing(p.get("dxi10"))
        if v is None or not 0<=v<=250:continue
        rows.append([round(lon,4),round(lat,4),v,direction,names.get(str(sid).zfill(8),"")[:40],t.isoformat().replace("+00:00","Z")])
    return rows

def retain_recent_hours(doc,previous,now):
    rows={}
    def accept(r):
        if not isinstance(r,list) or len(r)!=7 or not isinstance(r[2],str):return
        t=stamp({"validity_time":r[3]})
        if not t or t.minute or t.second or not timedelta(0)<=now-t<=timedelta(hours=3):return
        if not all(isinstance(v,(int,float)) and math.isfinite(v) for v in r[:2]):return
        vals=[v if isinstance(v,(int,float)) and math.isfinite(v) and lo<=v<=hi else None for v,(lo,hi) in zip(r[4:],((-55,55),(0,250),(0,400)))]
        if not any(v is not None for v in vals):return
        key=(r[2],r[3],r[0],r[1]);old=rows.get(key)
        rows[key]=r[:4]+[v if v is not None else old[i+4] if old else None for i,v in enumerate(vals)]
    for r in previous.get("web_hourly",[]):accept(r)
    for r in doc.get("web_hourly",[]):accept(r)
    doc["web_hourly"]=list(rows.values());return doc

def previous_snapshot(now):
    """Read the actual preceding Git commit, not a CDN-cached rolling branch."""
    import subprocess
    ref="refs/heads/kfs-live-stations-snapshot"
    try:
        # The Actions checkout already has an authenticated origin. A direct Git
        # fetch observes the exact branch tip and keeps the snapshot atomically.
        subprocess.run(["git","fetch","--depth=1","--no-tags","origin",ref],
                       check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=18)
        sha=subprocess.check_output(["git","rev-parse","FETCH_HEAD"],timeout=5,text=True).strip()
        raw=subprocess.check_output(["git","show",sha+":live-temperatures.json"],timeout=8)
        d=json.loads(raw)
        if d.get("web_gusts_schema")!=1 or not isinstance(d.get("web_gusts"),list) or not d["web_gusts"]:
            raise ValueError("invalid previous observation snapshot")
        print("LIVE_PREVIOUS_SNAPSHOT",sha,d.get("generated_utc"),flush=True)
        return d
    except (OSError,ValueError,TypeError,subprocess.SubprocessError) as exc:
        # Do not publish a snapshot that silently drops already measured history.
        # The next normal scheduled run retries the atomic source.
        raise RuntimeError("Previous live snapshot unavailable; preserving published history") from exc

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--self-test",action="store_true")
    args=parser.parse_args()
    now=datetime.now(timezone.utc)
    if args.self_test:
        p={"t":280.15,"rr_per":0,"fxi10":10,"dxi10":270,"validity_time":now.isoformat()}
        current={str(i):(2,48,p) for i in range(100)}
        current["old"]=(2,48,dict(p,validity_time=(now-timedelta(hours=3)).isoformat()))
        d=build(current,{}, {}, {},now)
        assert len(d["rows"])==100 and len(d["web_weather"])==100 and d["rows"][0][2]==7 and d["web_weather"][0][3]==0
        assert len(d["web_gusts"])==100 and d["web_gusts"][0][2:4]==[36,270]
        h0=now.replace(minute=0,second=0,microsecond=0)
        h={"t":280.15,"fxi":20,"dxi":240,"rr1":1.5,"validity_time":h0.isoformat()}
        d=build(current,{"123":(2,48,h)}, {}, {},now)
        assert d["web_hourly"]==[[2,48,"00000123",h0.isoformat().replace("+00:00","Z"),7,72,1.5]]
        assert retain_recent_hours({"web_hourly":[]},d,now)["web_hourly"]==d["web_hourly"]
        assert not retain_recent_hours({"web_hourly":[]},d,now+timedelta(hours=4))["web_hourly"]
        new=dict(p,raf10=22,ddraf10=245,fxi10=None,dxi10=None,validity_time=now.isoformat())
        d=build({str(i):(2,48,new) for i in range(100)},{"0":(2,48,h)}, {}, {},now)
        assert len(d["web_gusts_10m"])==100 and d["web_gusts_10m"][0][2:4]==[79.2,245]
        assert len(d["web_gusts"])==100 and all(r[2]==79.2 for r in d["web_gusts"])
        snap=now.replace(minute=now.minute//6*6,second=0,microsecond=0)
        d={"web_gusts_10m":[[2,48,79.2,245,"MELUN",snap.isoformat()]]}
        d=retain_gust10_history(d,{},now)
        assert d["web_gust10_history"]["stations"][0][3][-1]==79.2
        assert d["web_gust10_history"]["stations"][0][3][-2] is None
        hist={"web_gust10_history":{"times":[snap.isoformat()],"stations":[[i,48,"x",[70]] for i in range(100)]}}
        assert gust_gap_slot(hist,snap+timedelta(minutes=18),set())==snap+timedelta(minutes=6)
        assert gust_gap_slot(hist,snap+timedelta(minutes=18),{("infrahoraire-6m",snap+timedelta(minutes=6))})==snap+timedelta(minutes=12)
        print("Compact live observations tests passed")
        return
    auth=m.token()
    now=datetime.now(timezone.utc)
    previous=previous_snapshot(now)
    attempted=set()
    extra={};gap=None
    # Météo-France publishes six-minute packets at six-minute cadence.
    # Try at H+3; an early unavailable packet falls back to actual older data.
    base=now-timedelta(minutes=3)
    base=base.replace(minute=(base.minute//6)*6,second=0,microsecond=0)
    # Hourly packets are nominally published at H+10, independently of the 6m feed.
    end=(now-timedelta(minutes=10)).replace(minute=0,second=0,microsecond=0)
    # A delayed or incomplete six-minute packet must not block the Live feed.
    # Keep the actual observation timestamps and the existing freshness checks.
    def packet(period, when):
        attempted.add((period,when))
        from urllib.request import Request, urlopen
        from urllib.parse import urlencode
        query=urlencode({"format":"geojson","date":when.strftime("%Y-%m-%dT%H:%M:%SZ")})
        try:
            req=Request(m.API+"/"+period+"?"+query,headers={"Authorization":"Bearer "+auth,"Accept":"application/json"})
            with urlopen(req,timeout=20) as response:
                payload=json.load(response)
            features=payload if isinstance(payload,list) else payload.get("features",[])
            return m.stations([x for x in features if isinstance(x,dict) and (x.get("geometry") or {}).get("type")=="Point"])
        except (OSError,ValueError,TypeError,AttributeError) as exc:
            print("Live packet unavailable:",period,when.isoformat(),type(exc).__name__,flush=True)
            return {}
    from concurrent.futures import ThreadPoolExecutor
    def count_fresh(data):
        return sum(1 for lon,lat,p in data.values() if -5.8<=lon<=10 and 41.1<=lat<=51.6
                   and (t:=stamp(p)) and timedelta(0)<=datetime.now(timezone.utc)-t<=timedelta(minutes=90)
                   and (v:=m.kelvin(p.get("t"))) is not None and -55<=v<=55)
    with ThreadPoolExecutor(max_workers=2) as pool:
        def recent_hourly():
            data=packet("horaire",end)
            if count_fresh(data)<100:
                previous=packet("horaire",end-timedelta(hours=1))
                if count_fresh(previous)>count_fresh(data):
                    return previous
            return data
        hourly_future=pool.submit(recent_hourly)
        current=packet("infrahoraire-6m",base)
        if count_fresh(current)<100:
            for offset in (6,12,24):
                candidate=packet("infrahoraire-6m",base-timedelta(minutes=offset))
                if count_fresh(candidate)>count_fresh(current):
                    current=candidate
                if count_fresh(current)>=100:
                    break
        gap=gust_gap_slot(previous,base,attempted)
        if gap is not None:
            extra=packet("infrahoraire-6m",gap)
            print("LIVE_GUST10_BACKFILL",gap.isoformat(),len(extra),"stations",flush=True)
        hourly=hourly_future.result()
    if count_fresh(current)<100 and count_fresh(hourly)>=100:
        print("Live: using actual recent hourly observations as fallback",flush=True)
        # Hourly sunshine/precipitation cannot be treated as six-minute totals.
        current={sid:(lon,lat,{k:v for k,v in p.items() if k not in ("rr_per","insolh")})
                 for sid,(lon,lat,p) in hourly.items()}
    elevations={}
    names=m.station_names(elevations)
    now=datetime.now(timezone.utc)
    doc=build(current,hourly,names,elevations,now)
    fresh=len(doc["web_gusts"])
    if gap is not None and extra:
        recovered=gust10_from_packet(extra,names,now,gap)
        doc["_gust10_backfill"]=recovered
        doc["web_gusts_recent_peaks"].extend(recovered)
        doc["web_gusts"].extend(recovered)
        doc["web_gusts_10m"].extend(recovered)
        print("LIVE_GUST10_RECOVERED",gap.isoformat(),len(recovered),"valid raf10",flush=True)
    doc=retain_gust10_history(retain_recent_hours(retain_recent_gusts(doc,previous,now),previous,now),previous,now)
    doc=retain_daily_gust_peaks(doc,previous,now)
    attempts={t for t in previous.get("web_gust10_backfill_attempts",[]) if (p:=stamp({"validity_time":t})) and timedelta(0)<=now-p<=timedelta(minutes=90)}
    if gap is not None:attempts.add(gap.isoformat().replace("+00:00","Z"))
    doc["web_gust10_backfill_attempts"]=sorted(attempts)
    doc.pop("_gust10_backfill",None)
    print("LIVE_GUSTS",fresh,"received,",len(doc["web_gusts"]),"published;",len(doc["web_gusts_10m"]),"10-minute readings",flush=True)
    out=Path("station-live");out.mkdir(exist_ok=True)
    (out/"live-temperatures.json").write_text(json.dumps(doc,ensure_ascii=False,separators=(",",":")),encoding="utf-8")
    print("LIVE_STATIONS",doc["observation_utc"],len(doc["rows"]),len(doc["web_weather"]),flush=True)
if __name__=="__main__":main()
