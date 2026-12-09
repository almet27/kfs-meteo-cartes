#!/usr/bin/env python3
"""KFS V2 experimental synoptic scenarios: complete IFS ENS + GEFS Z500.

Input is a JSON object with run_utc, valid_utc, lead_hours, units="gpm",
lat/lon arrays on GRID, and sources {ifs_ens, gefs}. Each source has the
same run_utc/valid_utc and members {"1": [flattened latitude-major Z500], ...}.
Native field acquisition/regridding must validate GRIB provenance separately.
Output is diagnostic, not calibrated probability or operational guidance.
"""
import argparse
import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

GRID_LAT = tuple(30 + 2.5*i for i in range(21))
GRID_LON = tuple(-65 + 2.5*i for i in range(43))
EXPECTED = {"ifs_ens": 50, "gefs": 30}
LEADS = tuple(range(168,361,24))
# Provisional sensitivity settings; not learned on a verification archive.
DEFAULT_THRESHOLD = 120.0
AREA = tuple(math.cos(math.radians(lat)) for lat in GRID_LAT for _ in GRID_LON)
AREA_TOTAL = sum(AREA)

def utc(s):
    d = datetime.fromisoformat(s.replace("Z","+00:00"))
    if d.tzinfo is None or d.utcoffset() != timedelta(0):
        raise ValueError("Explicit UTC required")
    return d.astimezone(timezone.utc)

def validated(data):
    run, valid = utc(data["run_utc"]), utc(data["valid_utc"])
    lead = data["lead_hours"]
    if type(lead) is not int or lead not in LEADS or run.hour not in (0,12) or run.minute or run.second or run.microsecond:
        raise ValueError("Only main-cycle daily J+7 to J+15 supported")
    if valid != run + timedelta(hours=lead):
        raise ValueError("Inconsistent valid time")
    if tuple(data["lat"]) != GRID_LAT or tuple(data["lon"]) != GRID_LON or data["units"] != "gpm":
        raise ValueError("Unexpected grid or Z500 units")
    if set(data["sources"]) != set(EXPECTED):
        raise ValueError("Both ensembles required")
    members = []
    for source,count in EXPECTED.items():
        s = data["sources"][source]
        if utc(s["run_utc"]) != run or utc(s["valid_utc"]) != valid:
            raise ValueError("Mixed ensemble cycles or valid times")
        if set(s["members"]) != {str(i) for i in range(1,count+1)}:
            raise ValueError("Incomplete or unexpected perturbed ensemble: "+source)
        for i in range(1,count+1):
            field = s["members"][str(i)]
            if len(field) != len(AREA) or any(type(x) not in (float,int) or not math.isfinite(x) or not 3500 <= x <= 6500 for x in field):
                raise ValueError("Invalid Z500 field")
            members.append((source,i,0.5/count,field))
    return run,valid,lead,members

def distance(a,b):
    return math.sqrt(sum(w*(x-y)**2 for w,x,y in zip(AREA,a,b))/AREA_TOTAL)

def scenarios(data, threshold=DEFAULT_THRESHOLD):
    if not math.isfinite(threshold) or not 0 < threshold <= 1000:
        raise ValueError("Invalid experimental threshold")
    run,valid,lead,members = validated(data)
    n = len(members)
    pair = {(i,j):distance(members[i][3],members[j][3])
            for i in range(n) for j in range(i+1,n)}
    def dist(i,j):
        return 0.0 if i==j else pair[min(i,j),max(i,j)]
    groups = [(i,) for i in range(n)]
    # Complete-linkage: a chain of intermediate members cannot merge
    # two patterns whose maximum pairwise separation exceeds threshold.
    while len(groups)>1:
        d,i,j = min((max(dist(a,b) for a in groups[i] for b in groups[j]),i,j)
                    for i in range(len(groups)) for j in range(i+1,len(groups)))
        if d > threshold:
            break
        groups[i] = tuple(sorted(groups[i]+groups[j]))
        groups.pop(j)
    output=[]
    for group in groups:
        mass = sum(members[i][2] for i in group)
        medoid = min(group,key=lambda i:(sum(members[j][2]*dist(i,j) for j in group),i))
        counts = {s:sum(members[i][0]==s for i in group) for s in EXPECTED}
        output.append({
            "weighted_member_share":mass,
            "member_count":len(group),
            "provider_counts":counts,
            "provider_member_shares":{s:counts[s]/EXPECTED[s] for s in EXPECTED},
            "representative":{"source":members[medoid][0],"member":members[medoid][1]},
            "members":[{"source":members[i][0],"member":members[i][1]} for i in group],
            "diameter_gpm":round(max(dist(i,j) for i in group for j in group),3),
        })
    output.sort(key=lambda s:-s["weighted_member_share"])
    assert abs(sum(s["weighted_member_share"] for s in output)-1)<1e-10
    for i,scenario in enumerate(output,1):
        scenario["id"]=i
    return {"schema":1,"model":"kfs-v2","status":"experimental",
            "run_utc":run.isoformat(),"valid_utc":valid.isoformat(),"lead_hours":lead,
            "method":"area-weighted Z500 RMSE, complete linkage, equal provider mass",
            "threshold_gpm":threshold,"provider_weights":{"ifs_ens":.5,"gefs":.5},
            "member_counts":EXPECTED.copy(),"scenario_count":len(output),
            "notice":"Uncalibrated member shares, not probabilities; threshold provisional; Z500 only.",
            "scenarios":output}

def self_test():
    from copy import deepcopy
    run="2026-12-09T12:00:00+00:00"
    valid="2026-12-19T12:00:00+00:00"
    payload={"run_utc":run,"valid_utc":valid,"lead_hours":240,"units":"gpm",
             "lat":GRID_LAT,"lon":GRID_LON,"sources":{}}
    # Synthetic patterns only, not actual forecasts. Different spatial shapes.
    a=[5500+2*(lat-55) for lat in GRID_LAT for lon in GRID_LON]
    b=[a[i]+450+2*GRID_LON[i%len(GRID_LON)] for i in range(len(AREA))]
    for source,count in EXPECTED.items():
        payload["sources"][source]={"run_utc":run,"valid_utc":valid,
            "members":{str(i):a if source=="ifs_ens" else b for i in range(1,count+1)}}
    result=scenarios(payload)
    assert result["scenario_count"]==2
    assert all(abs(s["weighted_member_share"]-.5)<1e-10 for s in result["scenarios"])
    assert sorted(s["member_count"] for s in result["scenarios"])==[30,50]
    assert all(s["diameter_gpm"]==0 for s in result["scenarios"])
    for damage in ("missing","wrong_cycle","wrong_valid","nan","wrong_units"):
        bad=deepcopy(payload)
        if damage=="missing":
            del bad["sources"]["gefs"]["members"]["30"]
        elif damage=="wrong_cycle":
            bad["sources"]["gefs"]["run_utc"]="2026-12-09T00:00:00+00:00"
        elif damage=="wrong_valid":
            bad["sources"]["gefs"]["valid_utc"]="2026-12-19T00:00:00+00:00"
        elif damage=="nan":
            bad["sources"]["gefs"]["members"]["1"][0]=float("nan")
        else:
            bad["units"]="dam"
        try:
            scenarios(bad)
        except ValueError:
            pass
        else:
            raise AssertionError("Invalid input accepted: "+damage)
    # A bridge must not join patterns separated by more than threshold.
    bridge=[x+90 for x in a]
    distant=[x+180 for x in a]
    for s in payload["sources"].values():
        for key in s["members"]:
            s["members"][key]=[a,bridge,distant][int(key)%3]
    result=scenarios(payload)
    assert result["scenario_count"]==2
    assert all(s["diameter_gpm"]<=DEFAULT_THRESHOLD for s in result["scenarios"])
    print("KFS V2 ensemble scenario synthetic regression passed")

def unique_pairs(items):
    result={}
    for key,value in items:
        if key in result:
            raise ValueError("Duplicate JSON key: "+key)
        result[key]=value
    return result

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--self-test",action="store_true")
    parser.add_argument("--input",type=Path)
    parser.add_argument("--threshold",type=float,default=DEFAULT_THRESHOLD)
    args=parser.parse_args()
    if args.self_test:
        self_test()
        return
    if not args.input:
        parser.error("--input required")
    data=json.loads(args.input.read_text(),object_pairs_hook=unique_pairs)
    print(json.dumps(scenarios(data,args.threshold),ensure_ascii=False,indent=2,allow_nan=False))

if __name__=="__main__":
    main()
