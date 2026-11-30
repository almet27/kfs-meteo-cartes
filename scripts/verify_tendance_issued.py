#!/usr/bin/env python3
"""Verify issued KFS grid-point pressure, with strictly paired component scores.
Upper-air fields are archived but not scored without a verified ERA5 source.
"""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import math
from collections import defaultdict
from build_model_skill import request_json

ROOT=Path("data/tendance-verification")
MODELS=("kfs","ifs","aifs-single","gfs")
LEADS=("j3","j7","j10","j15")
def dt(s):
    return datetime.fromisoformat(s.replace("Z","+00:00"))
def numeric(x):
    return isinstance(x,(int,float)) and math.isfinite(x)
def read_issued(root,now):
    selected={}
    for path in sorted((root/"issued").glob("*.json")):
        obj=json.loads(path.read_text())
        issued=dt(obj["generated_utc"])
        for s in obj["stages"]:
            valid=dt(s["valid_utc"])
            lead=s["id"]
            if lead not in LEADS or not issued<valid or issued>now:
                continue
            run=dt(s["runs_utc"]["ifs"])
            if valid-run!=timedelta(days=int(lead[1:])) or any(dt(v)>issued for v in s["runs_utc"].values()):
                continue
            # First published generation for each reference cycle and lead.
            key=(run,lead)
            if key not in selected or issued<selected[key][0]:
                selected[key]=(issued,s)
    return selected
def fetch_truth(samples,valid):
    day=valid.date().isoformat()
    payload=request_json("https://archive-api.open-meteo.com/v1/archive",{
        "latitude":",".join(str(p["lat"]) for p in samples),
        "longitude":",".join(str(p["lon"]) for p in samples),
        "start_date":day,"end_date":day,"hourly":"pressure_msl",
        "models":"era5","timezone":"GMT","cell_selection":"nearest"})
    if not isinstance(payload,list) or len(payload)!=len(samples):
        raise ValueError("ERA5: unexpected point count")
    result=[]
    for item,p in zip(payload,samples):
        if abs(item["latitude"]-p["lat"])>0.26 or abs(item["longitude"]-p["lon"])>0.26:
            raise ValueError("ERA5: grid mismatch")
        h=item["hourly"]
        values=dict(zip(h["time"],h["pressure_msl"]))
        v=values.get(valid.strftime("%Y-%m-%dT%H:%M"))
        result.append(v if numeric(v) and 850<=v<=1100 else None)
    return result
def cell():
    return {"n":0,"sum_abs":{m:0.0 for m in MODELS}}
def add(bucket,observed,predictions):
    if not numeric(observed) or not all(numeric(predictions.get(m)) for m in MODELS):
        return
    bucket["n"]+=1
    for m in MODELS:
        bucket["sum_abs"][m]+=abs(predictions[m]-observed)
def summarize(bucket):
    n=bucket["n"]
    return {"n":n,"mae_hpa":{m:round(bucket["sum_abs"][m]/n,3) if n else None for m in MODELS}}
def main():
    now=datetime.now(timezone.utc)
    selected=read_issued(ROOT,now)
    daily=defaultdict(cell); monthly=defaultdict(cell)
    errors=[]; cache={}
    mature=now.date()-timedelta(days=5)
    scored_runs=set()
    for (run,lead),(issued,s) in sorted(selected.items()):
        valid=dt(s["valid_utc"])
        if valid.date()>mature:
            continue
        # First 12 nodes are French cities; the other 8 sample Atlantic/Europe.
        for zone,points in (("france",s["samples"][:12]),("europe_atlantique",s["samples"][12:])):
            key=(valid,tuple((p["lat"],p["lon"]) for p in points))
            try:
                if key not in cache:
                    cache[key]=fetch_truth(points,valid)
                observations=cache[key]
            except Exception as exc:
                errors.append(str(valid)+" "+zone+": "+str(exc)[:200])
                continue
            for p,obs in zip(points,observations):
                pred={m:p["fields"][m]["pressure_msl"] for m in MODELS}
                add(daily[(valid.date().isoformat(),lead,zone)],obs,pred)
                add(monthly[(valid.strftime("%Y-%m"),lead,zone)],obs,pred)
                if obs is not None: scored_runs.add((run.isoformat(),lead))
    def pack(groups):
        out={}
        for (date,lead,zone),v in sorted(groups.items()):
            out.setdefault(date,{}).setdefault(lead,{})[zone]=summarize(v)
        return out
    report={"schema":1,"generated_utc":now.isoformat(),"reference":"ERA5 via Open-Meteo; grid-point MSLP, not station observations",
            "method":"First issued KFS generation per IFS cycle/lead; identical valid UTC and paired points for all models; MAE in hPa.",
            "models":list(MODELS),"archived_cycle_leads":len(selected),"scored_cycle_leads":len(scored_runs),
            "upper_air_status":"Archived T850 and Z500; independent reference not yet configured",
            "daily":pack(daily),"monthly":pack(monthly),"errors":errors[:100]}
    ROOT.mkdir(parents=True,exist_ok=True)
    if errors:
        raise SystemExit("ERA5 incomplete: "+str(errors[:3]))
    (ROOT/"scores.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
    print(json.dumps({"archived":len(selected),"scored":len(scored_runs)}))
if __name__=="__main__":
    main()
