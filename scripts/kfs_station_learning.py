#!/usr/bin/env python3
"""Prospective KFS training at real stations; no weights go live automatically."""
import argparse, json, math, itertools
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen, Request
from build_model_skill import SITES, MODELS
from build_model_regimes import POINTS, REGIMES, features

ROOT=Path("data/kfs-learning")
CORE=("ifs","aifs","gfs")
MONITOR=(*CORE,"aigfs","icon")
API={**MODELS,"icon":"icon_global"}
FIELDS={"temperature_2m":("°C",0),"precipitation":("mm",2)}
LEADS=tuple(range(24,361,24))
UTC=timezone.utc

def stamp(s): return datetime.fromisoformat(str(s).replace("Z","+00:00")).astimezone(UTC)
def iso(t): return t.isoformat()
def number(x): return isinstance(x,(int,float)) and not isinstance(x,bool) and math.isfinite(x)
def dist(a,b,c,d): return 111.195*math.hypot(a-c,(b-d)*math.cos(math.radians((a+c)/2)))
def read(path,default):
    return json.loads(path.read_text()) if path.exists() else default
def write(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data,ensure_ascii=False,separators=(",",":"),allow_nan=False)+"\n")
    tmp.replace(path)
def observations(doc):
    h=doc["web_history"]
    if h.get("schema")!=1: raise ValueError("Schéma stations inconnu")
    times=[stamp(t) for t in h["times"]]
    if len(set(times))!=len(times): raise ValueError("Heures stations dupliquées")
    stations={}
    for lon,lat,sid,name,series in h["stations"]:
        if not all(number(x) for x in (lat,lon)) or not -6<=lon<=11 or not 41<=lat<=52: continue
        stations[str(sid)]={"lat":lat,"lon":lon,"name":name,"values":{iso(t):row for t,row in zip(times,series) if isinstance(row,list)}}
    return stations
def choose_sites(stations):
    selected={}
    for city,lat,lon in (*SITES,("Évreux",49.024,1.15)):
        candidates=sorted((dist(lat,lon,s["lat"],s["lon"]),sid,s) for sid,s in stations.items() if sid not in selected)
        if not candidates or candidates[0][0]>35: continue
        km,sid,s=candidates[0]
        selected[sid]={"city":city,"station":s["name"],"lat":s["lat"],"lon":s["lon"],"distance_km":round(km,1)}
    return selected
def base(lead):
    h=lead/24
    points=[(3,(50,30,20)),(7,(40,40,20)),(10,(40,20,30)),(15,(20,30,40))]
    a=b=points[0]
    for q in points[1:]:
        if h<=q[0]: b=q; break
        a=b=q
    f=max(0,min(1,(h-a[0])/(b[0]-a[0]))) if b[0]!=a[0] else 0
    w=[x+(y-x)*f for x,y in zip(a[1],b[1])]
    return [x/sum(w) for x in w]
def forecast(model,run,sites):
    ids=list(sites)
    coords=[(sites[s]["lat"],sites[s]["lon"]) for s in ids]+list(POINTS.values())
    q={"latitude":",".join(str(a) for a,b in coords),"longitude":",".join(str(b) for a,b in coords),
       "models":API[model],"run":run.strftime("%Y-%m-%dT%H:%M"),"hourly":",".join((*FIELDS,"pressure_msl")),
       "forecast_days":16,"timezone":"GMT","temperature_unit":"celsius","precipitation_unit":"mm"}
    req=Request("https://single-runs-api.open-meteo.com/v1/forecast?"+urlencode(q),headers={"User-Agent":"KFS learning verification"})
    with urlopen(req,timeout=60) as response: payload=json.load(response)
    if not isinstance(payload,list) or len(payload)!=len(coords): raise ValueError("Sites ou points synoptiques incomplets")
    out={}
    for sid,row in zip(ids,payload):
        h=row.get("hourly",{}); units=row.get("hourly_units",{})
        lookup={iso(stamp(t+"+00:00") if len(t)==16 else stamp(t)):i for i,t in enumerate(h.get("time",[]))}
        for lead in LEADS:
            valid=iso(run+timedelta(hours=lead)); i=lookup.get(valid)
            if i is None: continue
            for field,(unit,_) in FIELDS.items():
                values=h.get(field,[])
                if units.get(field)!=unit or i>=len(values) or not number(values[i]): continue
                v=values[i]
                if field=="precipitation" and v<0: continue
                out[(sid,valid,lead,field)]=v
    pressure={}
    for name,row in zip(POINTS,payload[len(ids):]):
        h=row.get("hourly",{}); units=row.get("hourly_units",{})
        if units.get("pressure_msl")!="hPa": continue
        pressure[name]={iso(stamp(t+"+00:00") if len(t)==16 else stamp(t)):v for t,v in zip(h.get("time",[]),h.get("pressure_msl",[])) if number(v) and 850<=v<=1100}
    regimes={}
    for lead in LEADS:
        valid=iso(run+timedelta(hours=lead))
        p={name:pressure.get(name,{}).get(valid) for name in POINTS}
        if all(number(v) for v in p.values()):
            regimes[lead]={name:bool(event) for name,(_,event) in features(p).items()}
    return out,regimes
def consensus(regimes,lead):
    votes=[regimes.get(m,{}).get(lead) for m in CORE]
    votes=[v for v in votes if v is not None]
    if len(votes)<2: return "unknown"
    active=[name for name in REGIMES if sum(bool(v[name]) for v in votes)>=2 and sum(bool(v[name]) for v in votes)>len(votes)/2]
    if len(votes)==2 and any(votes[0][k]!=votes[1][k] for k in REGIMES): return "uncertain"
    if len(active)>1: return "mixed"
    return active[0] if active else "neutral"
def historical_regime_skill(now):
    # Existing retrospective SLP regime detection scores, NOT local conditional forecast errors.
    # Pool confusion counts on common samples, excluding recent unverified months.
    reports=[]
    for path in sorted(Path("data/model-skill").glob("????-??-regimes.json")):
        try:
            d=json.loads(path.read_text())
            if d.get("schema")!=1 or not d.get("run_dates"): continue
            if max(stamp(x+"T00:00:00+00:00") for x in d["run_dates"])+timedelta(days=21)>now: continue
            reports.append(d)
        except (OSError,ValueError,KeyError,TypeError): continue
    result={}
    for regime in REGIMES:
        result[regime]={}
        for lead in LEADS:
            i=lead//24-1
            totals={m:{k:0 for k in ("tp","tn","fp","fn")} for m in CORE}
            months=0; event_runs=nonevent_runs=0
            for d in reports:
                try:
                    row=d["regimes"][regime]; counts=[row["confusion"][m][i] for m in CORE]
                    if any(not isinstance(x,dict) or any(not number(x.get(k)) or x[k]<0 for k in totals[CORE[0]]) for x in counts): continue
                    event=[x["tp"]+x["fn"] for x in counts]; non=[x["tn"]+x["fp"] for x in counts]
                    if len(set(event))!=1 or len(set(non))!=1: continue
                    for m,x in zip(CORE,counts):
                        for k in totals[m]: totals[m][k]+=x[k]
                    event_runs+=row["event_run_n"][i]; nonevent_runs+=row["nonevent_run_n"][i]; months+=1
                except (KeyError,TypeError,IndexError): continue
            scores={}
            for m,x in totals.items():
                p=x["tp"]+x["fn"]; n=x["tn"]+x["fp"]
                if p>=40 and n>=40 and event_runs>=10 and nonevent_runs>=10 and months>=3:
                    scores[m]=round(50*(x["tp"]/p+x["tn"]/n),2)
            result[regime][str(lead)]={"scores_pct":scores,"months":months,"event_run_n":event_runs,"nonevent_run_n":nonevent_runs,"best":max(scores,key=scores.get) if scores else None}
    return result
def collect(state,sites,now):
    run=now.replace(hour=0,minute=0,second=0,microsecond=0)
    if now.hour<8 or iso(run) in state["runs"]: return
    preds={}
    regimes={}
    errors={}
    for model in MONITOR:
        try:
            values,regimes[model]=forecast(model,run,sites)
            for key,v in values.items(): preds.setdefault(key,{})[model]=v
        except Exception as e:
            errors[model]=str(e)[:180]
            if getattr(e,"code",None)==429: break
    issued=datetime.now(UTC)
    if issued>=run+timedelta(hours=min(LEADS)): return
    for (sid,valid,lead,field),v in preds.items():
        if all(m in v for m in CORE):
            state["pending"].append({"sid":sid,"run":iso(run),"issued":iso(issued),"valid":valid,"lead":lead,"field":field,"p":v,"regime":consensus(regimes,lead),"regime_votes":{m:regimes.get(m,{}).get(lead) for m in CORE}})
    if any(all(m in v for m in CORE) for v in preds.values()):
        state["runs"][iso(run)]={"issued":iso(issued),"errors":errors}
    print("Forecast acquisition",len(preds),"candidate cases; errors",errors,flush=True)
def match(state,stations,sites,now):
    pending=[];added=0
    for r in state["pending"]:
        valid=stamp(r["valid"]);issued=stamp(r["issued"])
        if valid<=issued: continue
        s=stations.get(r["sid"]);ref=sites.get(r["sid"])
        row=s["values"].get(r["valid"]) if s and ref and dist(s["lat"],s["lon"],ref["lat"],ref["lon"])<.5 else None
        idx=FIELDS[r["field"]][1]
        if valid<=now and row is not None and len(row)>idx and number(row[idx]) and (r["field"]!="precipitation" or row[idx]>=0):
            state["pairs"].append({**r,"y":row[idx]});added+=1
        elif valid>=now-timedelta(hours=48): pending.append(r)
    state["pending"]=pending
    cutoff=now-timedelta(days=120)
    state["pairs"]=[r for r in state["pairs"] if stamp(r["valid"])>=cutoff]
    state["runs"]={k:v for k,v in state["runs"].items() if stamp(k)>=cutoff}
    return added
def mae(rows,w):
    return sum(abs(sum(w[i]*r["p"][m] for i,m in enumerate(CORE))-r["y"]) for r in rows)/len(rows)
def learn(rows,lead):
    days=sorted({r["run"][:10] for r in rows})
    out={"status":"collecting","n":len(rows),"run_days":len(days)}
    if len(days)<35: return out
    boundary=days[-10]
    # Purge every training case whose observation was not available before first test run.
    train=[r for r in rows if r["run"][:10]<boundary and r["valid"][:10]<boundary]
    test=[r for r in rows if r["run"][:10]>=boundary]
    if len({r["run"][:10] for r in train})<20 or len(train)<150 or len(test)<80 or len({r["sid"] for r in test})<8: return out
    # Avoid optimizing rain against an almost entirely dry sample.
    if rows[0]["field"]=="precipitation" and (sum(r["y"]>=.1 for r in train)<40 or sum(r["y"]>=.1 for r in test)<15): return out
    baseline=base(lead)
    grid=[(a/20,b/20,(20-a-b)/20) for a in range(2,17) for b in range(2,19-a) if 2<=20-a-b<=16]
    w=min(grid,key=lambda w:mae(train,w)+.05*sum(abs(x-y) for x,y in zip(w,baseline)))
    b=mae(test,baseline); candidate=mae(test,w)
    individual={m:sum(abs(r["p"][m]-r["y"]) for r in test)/len(test) for m in CORE}
    # Optional model comparisons always use their own explicitly labelled common subset.
    extra={}
    for m in MONITOR:
        if m in CORE: continue
        subset=[r for r in test if m in r["p"]]
        if subset: extra[m]={"n":len(subset),"mae":sum(abs(r["p"][m]-r["y"]) for r in subset)/len(subset),"baseline_mae_same_cases":mae(subset,baseline)}
    eligible=candidate<.98*min(b,*individual.values())
    return {**out,"status":"candidate" if eligible else "not_improved","training_n":len(train),"validation_n":len(test),"validation_start":boundary,"weights":dict(zip(CORE,w)),"baseline_mae":b,"candidate_mae":candidate,"individual_mae":individual,"optional_comparison":extra,"live":False}
def test():
    assert abs(sum(base(312))-1)<1e-9
    assert learn([],24)["status"]=="collecting"
    assert mae([{"p":{"ifs":1,"aifs":3,"gfs":2},"y":2}],(.25,.25,.5))==0
    zonal={k:k=="flux_zonal" for k in REGIMES}
    assert consensus({"ifs":{24:zonal},"aifs":{24:zonal}},24)=="flux_zonal"
    assert consensus({"ifs":{24:zonal}},24)=="unknown"
    assert consensus({"ifs":{24:zonal},"aifs":{24:{k:False for k in REGIMES}}},24)=="uncertain"
    assert len(LEADS)==15
    print("PASS: baseline, insufficient data, MAE, forecast regime consensus")
def main(path):
    now=datetime.now(UTC);doc=json.loads(path.read_text())
    if abs((now-stamp(doc["observation_utc"])).total_seconds())>5400: raise ValueError("Manifest stations non récent")
    stations=observations(doc)
    sites=read(ROOT/"sites.json",{})
    if not sites:
        sites=choose_sites(stations)
        if len(sites)<8: raise ValueError("Couverture stations insuffisante")
        write(ROOT/"sites.json",sites)
    state=read(ROOT/"state.json",{"runs":{},"pending":[],"pairs":[]})
    added=match(state,stations,sites,now)
    collect(state,sites,now)
    write(ROOT/"state.json",state)
    results={}
    for field in FIELDS:
        results[field]={str(lead):learn([r for r in state["pairs"] if r["lead"]==lead and r["field"]==field],lead) for lead in LEADS}
    conditional={}
    for field in FIELDS:
        conditional[field]={str(lead):{regime:learn([r for r in state["pairs"] if r["lead"]==lead and r["field"]==field and r.get("regime")==regime],lead) for regime in (*REGIMES,"neutral","mixed")} for lead in LEADS}
    regime_skill=historical_regime_skill(now)
    write(ROOT/"learning.json",{"schema":2,"conditional_metrics":conditional,"historical_regime_detection":regime_skill,"regime_method":"Forecast-only consensus of IFS/AIFS/GFS SLP proxies, no future observed regime used as input. Archived balanced accuracy is regime detection skill, not local conditional MAE.","updated_utc":iso(now),"reference":"Météo-France stations, température horaire et RR1","mode":"shadow","sites":len(sites),"matched":len(state["pairs"]),"pending":len(state["pending"]),"added":added,"metrics":results,"snow":"Not trained: no observed snowfall labels in the station history."})
    print("Station cases",len(state["pairs"]),"pending",len(state["pending"]))
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--test",action="store_true");p.add_argument("--manifest",type=Path);a=p.parse_args()
    if a.test:test()
    else:main(a.manifest)
