#!/usr/bin/env python3
"""Native GFS/IFS paired 3 h precipitation pilot for late France validity.
Separate from the operational GFS/ICON pilot. Phases describe valid-time diagnosis."""
from datetime import datetime,timedelta,timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from concurrent.futures import ThreadPoolExecutor
import json,numpy as np
from ecmwf.opendata import Client
import build_france_neighbours_ifs as ifs
from pilot_france_paired_hourly import gfs,hourly,phase_gfs,clean,iso,LON,LAT

UTC=timezone.utc
OUT=Path("forecast-maps/france/neighbours-ifs-gfs-3h-pilot")
def stamp(s):return datetime.fromisoformat(s.replace("Z","+00:00"))
def main():
    now=datetime.now(UTC)
    g_run=stamp(json.loads(Path("forecast-maps/france/neighbours-gfs/latest.json").read_text())["run_utc"])
    icon=json.loads(Path("forecast-maps/france/neighbours-hourly-pilot/latest3h.json").read_text())
    icon_end=max(stamp(f["valid_utc"]) for f in icon["frames"])
    client=Client(source="ecmwf",model="ifs",resol="0p25",maximum_retries=1,retry_after=5)
    i_run=ifs.utc(client.latest(stream="oper",type="fc",step=144,param="ptype"))
    if not all(timedelta(0)<=now-r<timedelta(hours=30) for r in (g_run,i_run)):raise ValueError("Runs too old")
    # Use the long 00/12 IFS cycle and native three-hour validity shared with GFS.
    ends=[h for h in range(3,145,3) if i_run+timedelta(hours=h)>max(now,icon_end-timedelta(hours=9))]
    if not ends:raise ValueError("No matching late validity")
    steps=sorted(set(ends+[h-3 for h in ends]))
    ifs.STEPS=steps
    with TemporaryDirectory() as td:
        tmp=Path(td)
        p=ifs.convert(ifs.extract(client,i_run,"tp",tmp),"water")
        phase=ifs.extract(client,i_run,"ptype",tmp)
    offset=int((i_run-g_run).total_seconds()/3600)
    if offset%3:raise ValueError("Cycle not aligned")
    gsteps=sorted({h+offset for h in steps})
    if min(gsteps)<0:raise ValueError("GFS coverage missing")
    with ThreadPoolExecutor(max_workers=4) as pool:
        g=dict(zip(gsteps,pool.map(lambda h:gfs(g_run,h),gsteps)))
    pending=[];frames=[]
    for h in ends:
        raw,start,typ=p[h]
        if start==h-3:b=raw
        elif start==0 and p[h-3][1]==0:b=raw-p[h-3][0]
        else:raise ValueError("IFS accumulation interval mismatch")
        if np.min(b)<-.15 or not np.isfinite(b).all():raise ValueError("Invalid IFS accumulation")
        b=np.maximum(b,0)
        ph,units,phase_start,typ=phase[h]
        if typ!="instant" or phase_start!=h or not np.isin(ph,[0,1,3,5,6,7,8,12]).all():raise ValueError("Unexpected IFS phase diagnostic "+str((units,typ,phase_start,np.unique(ph))))
        gh=h+offset
        a=hourly(g,gh,"gfs",duration=3);gp=phase_gfs(g[gh])
        if a is None or gp is None or not np.isfinite(a).all() or not np.isfinite(gp).all() or np.min(a)<0:raise ValueError("Invalid GFS interval or phase")
        t=i_run+timedelta(hours=h)
        name=f"pairedifs3-{g_run:%Y%m%d%H}-h{gh:03}.json"
        data={"schema":1,"status":"pilot_not_operational","model_runs":{"gfs":iso(g_run),"ifs":iso(i_run)},"valid_utc":iso(t),"interval_start_utc":iso(t-timedelta(hours=3)),"interval_hours":3,"spacing":.25,"lon":LON.tolist(),"lat":LAT.tolist(),"fields":{"gfs_3h_mm":clean(a),"ifs_3h_mm":clean(b),"gfs_phase_at_valid":clean(gp),"ifs_ptype_at_valid":clean(ph)},"metadata":{"ifs_precip_start":start,"ifs_precip_end":h,"ifs_phase_start":phase_start,"ifs_phase_units":units,"ifs_phase_type":typ,"gfs_end":{k:m for k,(v,m) in g[gh].items()},"gfs_start":{k:m for k,(v,m) in g[gh-3].items()}}}
        pending.append((name,data));frames.append({"file":name,"valid_utc":data["valid_utc"],"interval_start_utc":data["interval_start_utc"]})
        print("IFS-GFS 3h verified",data["valid_utc"],float(a.max()),float(b.max()),np.unique(gp),np.unique(ph),flush=True)
    if not frames or len(frames)!=len(ends):raise ValueError("Incomplete paired series")
    OUT.mkdir(parents=True,exist_ok=True)
    for name,data in pending:(OUT/name).write_text(json.dumps(data,separators=(",",":"),allow_nan=False))
    (OUT/"latest.json").write_text(json.dumps({"schema":1,"status":"pilot_not_operational","interval_hours":3,"run_utc":iso(g_run),"ifs_run_utc":iso(i_run),"frames":frames},separators=(",",":")))
if __name__=="__main__":main()
