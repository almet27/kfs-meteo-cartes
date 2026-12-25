#!/usr/bin/env python3
"""KFS France: geometric snow depth at valid time, joint IFS and GFS only."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from concurrent.futures import ThreadPoolExecutor
import json
import numpy as np
from ecmwf.opendata import Client
import build_france_neighbours_ifs as ef
from pilot_france_paired_hourly import fetch, decode, step_hours, clean, LON, LAT, iso

UTC=timezone.utc
OUT=Path("forecast-maps/france/neighbours-depth")
def stamp(x): return datetime.fromisoformat(x.replace("Z","+00:00"))

def ifs_depth(sd,rsn,h):
    water,unit,lead,typ=sd
    density,du,dh,dt=rsn
    if lead!=h or dh!=h or typ!="instant" or dt!="instant":raise ValueError("IFS depth timing")
    if unit in ("m","m of water equivalent"): water=1000*water
    elif unit not in ("kg m**-2","kg m-2","mm"):raise ValueError("IFS SWE units "+unit)
    if du not in ("kg m**-3","kg m-3","kg/m3"):raise ValueError("IFS density units "+du)
    valid=np.isfinite(water)&(water>=0)&((water==0)|(np.isfinite(density)&(density>=10)&(density<=1000)))
    # kg/m2 / kg/m3 = m. Grid-box representative thickness, not depth at a summit.
    cm=np.where(water==0,0,100*water/np.where(density>0,density,np.nan))
    return np.where(valid&(cm<=3000),cm,np.nan)

def gfs_depth(run,h):
    base=f"https://noaa-gfs-bdp-pds.s3.amazonaws.com/gfs.{run:%Y%m%d}/{run:%H}/atmos/gfs.t{run.hour:02}z.pgrb2.0p25.f{h:03d}"
    rows=[p.split(":") for p in fetch(base+".idx").decode("ascii").splitlines()]
    targets=[(int(p[1]),int(rows[i+1][1])-1) for i,p in enumerate(rows[:-1]) if len(p)>=6 and p[3]=="SNOD" and p[4]=="surface"]
    if len(targets)!=1:raise ValueError("GFS physical ground snow depth absent")
    a,b=targets[0];v,m=decode(fetch(base,{"Range":f"bytes={a}-{b}"}),run,h,"nearest")
    if m["units"]!="m" or m["stepType"]!="instant" or step_hours(m["endStep"])!=h or m["typeOfLevel"]!="surface" or m["parameterCategory"]!=1 or m["parameterNumber"]!=11:raise ValueError("Unexpected SNOD metadata "+str(m))
    return np.where(np.isfinite(v)&(v>=0)&(v<=30),100*v,np.nan)

def gfs_land(run,h):
    base=f"https://noaa-gfs-bdp-pds.s3.amazonaws.com/gfs.{run:%Y%m%d}/{run:%H}/atmos/gfs.t{run.hour:02}z.pgrb2.0p25.f{h:03d}"
    rows=[p.split(":") for p in fetch(base+".idx").decode("ascii").splitlines()]
    targets=[(int(p[1]),int(rows[i+1][1])-1) for i,p in enumerate(rows[:-1]) if len(p)>=6 and p[3]=="LAND" and p[4]=="surface"]
    if len(targets)!=1:raise ValueError("GFS native land mask absent")
    a,b=targets[0];v,m=decode(fetch(base,{"Range":f"bytes={a}-{b}"}),run,h,"nearest")
    if m["stepType"]!="instant" or step_hours(m["endStep"])!=h or not np.isin(v,[0,1]).all():raise ValueError("GFS land mask invalid")
    return v.astype(bool)

def main():
    now=datetime.now(UTC)
    gc=stamp(json.loads(Path("forecast-maps/france/neighbours-gfs/latest.json").read_text())["run_utc"])
    client=Client(source="ecmwf",model="ifs",resol="0p25",maximum_retries=1,retry_after=5)
    ic=ef.utc(client.latest(stream="oper",type="fc",step=360,param="sd"))
    if not all(timedelta(0)<=now-r<timedelta(hours=30) for r in (ic,gc)):raise ValueError("Depth model cycles stale")
    offset=int((ic-gc).total_seconds()/3600)
    if offset%3:raise ValueError("Depth run alignment")
    leads=[h for h in list(range(3,145,3))+list(range(150,361,6)) if 3<=h+offset<=384 and ic+timedelta(hours=h)>=now-timedelta(hours=3)]
    land=gfs_land(gc,leads[0]+offset)
    if int(land.sum())<3000:raise ValueError("Land mask insufficient")
    ef.STEPS=leads
    with TemporaryDirectory() as td:
        tmp=Path(td)
        swe=ef.extract(client,ic,"sd",tmp)
        rho=ef.extract(client,ic,"rsn",tmp)
    def read(h):
        try:return gfs_depth(gc,h+offset)
        except Exception as e: print("GFS depth unavailable",h,str(e)[:200],flush=True);return None
    with ThreadPoolExecutor(max_workers=4) as pool:g=dict(zip(leads,pool.map(read,leads)))
    pending=[];frames=[]
    for h in leads:
        if g[h] is None:continue
        a=ifs_depth(swe[h],rho[h],h);b=g[h]
        good=land&np.isfinite(a)&np.isfinite(b)
        if good.sum()/land.sum()<.98:raise ValueError(f"Insufficient joint land depth at {h}: {good.sum()}/{land.sum()}")
        a=np.where(land,a,np.nan);b=np.where(land,b,np.nan)
        out=np.where(good,(a+b)/2,np.nan)
        t=ic+timedelta(hours=h);name=f"depth-{ic:%Y%m%d%H}-h{h:03}.json"
        d={"schema":1,"model_runs":{"ifs":iso(ic),"gfs":iso(gc)},"valid_utc":iso(t),"lead":h,"spacing":.25,"lon":LON.tolist(),"lat":LAT.tolist(),"units":"cm","method":"native GFS SNOD physical depth + IFS SWE/native snow density; mean 50/50; valid-time ground depth on native GFS land mask; sea is not applicable; no snowfall accumulation","fields":{"ifs_depth_cm":clean(a),"gfs_depth_cm":clean(b),"depth_cm":clean(out),"land_mask":clean(land.astype(int))}}
        frames.append({"valid_utc":d["valid_utc"],"file":name})
        pending.append((name,d))
        print("DEPTH",d["valid_utc"],int(good.sum()),float(np.nanmax(out)),flush=True)
    if len(frames)<60 or pending[-1][1]["lead"]!=360:raise ValueError("Depth catalogue incomplete")
    OUT.mkdir(parents=True,exist_ok=True)
    for name,d in pending:(OUT/name).write_text(json.dumps(d,separators=(",",":"),allow_nan=False))
    (OUT/"latest.json").write_text(json.dumps({"schema":1,"model_runs":{"ifs":iso(ic),"gfs":iso(gc)},"units":"cm","frames":frames},separators=(",",":")))
if __name__=="__main__":main()
