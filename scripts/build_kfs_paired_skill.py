#!/usr/bin/env python3
"""Prospective paired pressure verification for the published KFS synoptic model."""
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
import argparse
import json
import math
from build_model_skill import request_json

ROOT=Path("data/kfs-model-verification")
OUT=Path("data/model-skill")
MODELS=("kfs","ifs","aifs-single","gfs","graphcast")
LEADS=range(24,361,24)
HOURS=(0,6,12,18)
MIN_REFERENCE_DELAY=5

def utc(v):
    return datetime.fromisoformat(v.replace("Z","+00:00")).astimezone(timezone.utc)

def number(v):
    return isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v) and 850<=v<=1100

def load_runs():
    result=defaultdict(list)
    for p in sorted(ROOT.glob("??????????.json")):
        d=json.loads(p.read_text())
        run=utc(d["run_utc"])
        if d["schema"]!=1 or p.stem!=run.strftime("%Y%m%d%H") or run.hour not in HOURS:
            raise ValueError(f"Invalid archive {p}")
        result[run.strftime("%Y-%m")].append((run,d))
    return result

def get_truth(points,first,last):
    params={"latitude":",".join(str(p[0]) for p in points),
            "longitude":",".join(str(p[1]) for p in points),
            "hourly":"pressure_msl","models":"era5","timezone":"GMT",
            "cell_selection":"nearest","start_date":first.isoformat(),"end_date":last.isoformat()}
    raw=request_json("https://archive-api.open-meteo.com/v1/archive",params)
    rows=raw if isinstance(raw,list) else [raw]
    if len(rows)!=len(points):
        raise ValueError("Reference point count mismatch")
    result={}
    for point,row in zip(points,rows):
        if row.get("hourly_units",{}).get("pressure_msl")!="hPa":
            raise ValueError("Unexpected ERA5 pressure unit")
        h=row["hourly"]
        if len(h["time"])!=len(h["pressure_msl"]):
            raise ValueError("Reference time axis mismatch")
        result[point]=dict(zip(h["time"],h["pressure_msl"]))
    return result

def calculate(runs,truth,cutoff):
    groups={}
    for hour in HOURS:
        subset=[(r,d) for r,d in runs if r.hour==hour]
        series={m:[] for m in MODELS}
        counts=[]
        run_counts=[]
        for lead in LEADS:
            # At J+15 the intermediate KFS cycle has no IFS source by design.
            required=["kfs","aifs-single","gfs"]
            if hour in (0,12) or lead<360:
                required.append("ifs")
            errors={m:[] for m in MODELS}
            n_runs=0
            for run,d in subset:
                valid=run+timedelta(hours=lead)
                if valid.date()>cutoff:
                    continue
                detail=d["details"].get(str(lead),{})
                if not detail.get("valid_utc") or utc(detail["valid_utc"])!=valid:
                    continue
                samples=d["samples"].get(str(lead),[])
                if not samples:
                    continue
                batch={m:[] for m in MODELS}
                seen=set()
                for s in samples:
                    point=(s["lat"],s["lon"])
                    if point in seen:
                        raise ValueError("Duplicate archive point")
                    seen.add(point)
                    y=truth.get(point,{}).get(valid.strftime("%Y-%m-%dT%H:%M"))
                    if not number(y):
                        continue
                    fields=s["fields"]
                    vals={m:fields.get(m,{}).get("pressure_msl") for m in MODELS}
                    if not all(number(vals[m]) for m in required):
                        continue
                    for m,v in vals.items():
                        if number(v):
                            batch[m].append(abs(v-y))
                # Strict full spatial coverage for each included run.
                if not samples or len(batch["kfs"])!=len(samples):
                    continue
                n_runs+=1
                for m in MODELS:
                    errors[m].extend(batch[m])
            n=len(errors["kfs"])
            counts.append(n)
            run_counts.append(n_runs)
            for m in MODELS:
                # A line appears only on the exact common sample, never on a subset.
                series[m].append(round(sum(errors[m])/n,3) if n and len(errors[m])==n else None)
        groups[f"{hour:02d}Z"]={"series":series,"n":counts,"verified_runs":run_counts,"archived_runs":len(subset)}
    return groups

def build(month,runs,today):
    cutoff=today-timedelta(days=MIN_REFERENCE_DELAY)
    eligible=[(run,d) for run,d in runs if (run+timedelta(hours=24)).date()<=cutoff]
    truth={}
    if eligible:
        points=sorted({(s["lat"],s["lon"]) for _,d in eligible for samples in d["samples"].values() for s in samples})
        first=min((r+timedelta(hours=24)).date() for r,_ in eligible)
        last=min(cutoff,max((r+timedelta(hours=360)).date() for r,_ in eligible))
        truth=get_truth(points,first,last)
    groups=calculate(runs,truth,cutoff)
    return {"schema":1,"period":month,"metric":"pressure_msl","unit":"hPa",
            "reference":"ERA5 via Open-Meteo, points archivés KFS, validités UTC identiques",
            "method":"MAE appariée, échantillon commun à chaque cycle et échéance; GraphCast uniquement si couverture identique; IFS précédent possible à 06/18Z. Prévisions prospectives uniquement.",
            "status":"provisional","first_run_utc":runs[0][0].isoformat(),"last_run_utc":runs[-1][0].isoformat(),
            "steps":list(LEADS),"groups":groups}

def self_test():
    run=datetime(2026,12,4,0,tzinfo=timezone.utc)
    valid=run+timedelta(days=1)
    d={"details":{"24":{"valid_utc":valid.isoformat()}},"samples":{"24":[{"lat":48.5,"lon":-4.5,
        "fields":{m:{"pressure_msl":1000+i} for i,m in enumerate(MODELS)}}]}}
    truth={(48.5,-4.5):{valid.strftime("%Y-%m-%dT%H:%M"):1000.}}
    g=calculate([(run,d)],truth,valid.date())["00Z"]
    assert g["series"]["kfs"][0]==0 and g["series"]["gfs"][0]==3
    assert g["n"][0]==1 and g["verified_runs"][0]==1 and g["series"]["kfs"][1] is None
    del d["samples"]["24"][0]["fields"]["graphcast"]
    assert calculate([(run,d)],truth,valid.date())["00Z"]["series"]["graphcast"][0] is None
    assert calculate([(run,d)],truth,run.date())["00Z"]["series"]["kfs"][0] is None
    print("Paired KFS verification tests passed")

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--self-test",action="store_true")
    args=parser.parse_args()
    if args.self_test:
        self_test()
        return
    today=datetime.now(timezone.utc).date()
    OUT.mkdir(parents=True,exist_ok=True)
    for month,runs in load_runs().items():
        # Recheck recent months while verifying references mature; older archives stay intact.
        dest=OUT/(month+"-kfs-paired.json")
        if dest.exists() and (today-runs[-1][0].date()).days>45:
            continue
        result=build(month,runs,today)
        if dest.exists():
            old=json.loads(dest.read_text())
            for cycle,g in old["groups"].items():
                if any(a>b for a,b in zip(g["n"],result["groups"][cycle]["n"])):
                    raise ValueError("Reference coverage decreased; previous report preserved")
        dest.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n")
        print(month, {c:g["verified_runs"] for c,g in result["groups"].items()},flush=True)

if __name__=="__main__":
    main()
