#!/usr/bin/env python3
"""Compare native snowfall-water amounts over identical 3/6 hour windows.
The 3h estimate of fresh snow is a separate display conversion, never a native depth."""
from datetime import datetime,timedelta,timezone
from tempfile import TemporaryDirectory
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import json,numpy as np
from ecmwf.opendata import Client
import build_france_neighbours_ifs as ifs
from pilot_france_paired_hourly import icon_coord,icon_raw,step_hours,clean,iso,LON,LAT

UTC=timezone.utc
OUT=Path("forecast-maps/france/neighbours-snow-pilot")
def stamp(s):return datetime.fromisoformat(s.replace("Z","+00:00"))
def amount(d,h,duration):
    if h not in d:return None
    a,start,typ=d[h]
    if typ!="accum":return None
    if start==h-duration:b=a
    elif start==0 and h-duration in d and d[h-duration][1]==0:b=a-d[h-duration][0]
    else:return None
    if not np.isfinite(b).all() or np.min(b)<-.15:return None
    return np.maximum(b,0)
def icon_snow(run,h,geometry):
    idx,n,uuid,gridnum=geometry;values=[];meta=[]
    for field in ("snow_gsp","snow_con"):
        v,m=icon_raw(run,field,h)
        if len(v)!=n or m["uuidOfHGrid"]!=uuid or m["numberOfGridUsed"]!=gridnum or m["units"] not in ("kg m**-2","kg m-2","mm") or m["stepType"]!="accum" or m["typeOfLevel"]!="surface" or step_hours(m["startStep"])!=0 or step_hours(m["endStep"])!=h:raise ValueError("ICON SWE metadata incompatible")
        values.append(v[idx]);meta.append(m)
    return sum(values),meta
def main():
    now=datetime.now(UTC)
    source=json.loads(Path("forecast-maps/france/neighbours-hourly-pilot/latest3h.json").read_text())
    icon_run=stamp(source["icon_run_utc"])
    ic_last=max(stamp(f["valid_utc"]) for f in source["frames"])
    client=Client(source="ecmwf",model="ifs",resol="0p25",maximum_retries=1,retry_after=5)
    i_run=ifs.utc(client.latest(stream="oper",type="fc",step=144,param="sf"))
    if not all(timedelta(0)<=now-r<timedelta(hours=30) for r in (i_run,icon_run)):raise ValueError("Snow model cycle too old")
    ends=[h for h in range(3,145,3) if i_run+timedelta(hours=h)>=now-timedelta(hours=1)]
    if not ends:raise ValueError("No current snow frames")
    ifs.STEPS=sorted(set(ends+[h-3 for h in ends if h>3]))
    with TemporaryDirectory() as td:
        tmp=Path(td)
        im=ifs.convert(ifs.extract(client,i_run,"sf",tmp),"water")
        # AIFS native snow water equivalent is available at six-hour intervals only.
        aifs_run=None;am={}
        try:
            ac=Client(source="ecmwf",model="aifs-single",resol="0p25",maximum_retries=1,retry_after=5)
            aifs_run=ifs.utc(ac.latest(stream="oper",type="fc",step=144,param="sf"))
            if not timedelta(0)<=now-aifs_run<timedelta(hours=30):raise ValueError("AIFS cycle too old")
            va=[int((i_run+timedelta(hours=h)-aifs_run).total_seconds()/3600) for h in ends if h%6==0]
            va=[v for v in va if 6<=v<=144 and v%6==0]
            ifs.STEPS=sorted(set(va+[v-6 for v in va if v>6]))
            if ifs.STEPS:am=ifs.convert(ifs.extract(ac,aifs_run,"sf",tmp),"water")
        except Exception as e:print("AIFS optional not available",str(e)[:250],flush=True);am={};aifs_run=None
    offset=int((i_run-icon_run).total_seconds()/3600)
    if offset%3:raise ValueError("Snow cycles not aligned to 3 hours")
    ie=[h for h in ends if h+offset>=3 and i_run+timedelta(hours=h)<=ic_last]
    steps=sorted({h+offset for h in ie}|{h+offset-3 for h in ie}|{h+offset-6 for h in ie if h%6==0 and h+offset>=6})
    native={}
    if steps:
        geometry=icon_coord(icon_run)
        def read(h):
            try:return icon_snow(icon_run,h,geometry)
            except Exception as e:print("ICON snow unavailable",h,str(e)[:140],flush=True);return None
        with ThreadPoolExecutor(max_workers=4) as pool:native=dict(zip(steps,pool.map(read,steps)))
    pending=[];frames=[]
    def add(h,duration,b,a,other,other_run,meta):
        if not (np.isfinite(a).all() and np.isfinite(b).all()) or min(float(a.min()),float(b.min()))<-.15:raise ValueError("Invalid snowfall water values")
        a=np.maximum(a,0);b=np.maximum(b,0);t=i_run+timedelta(hours=h)
        name=f"snow{duration}-{i_run:%Y%m%d%H}-{other}-h{h:03}.json"
        data={"schema":1,"status":"pilot_not_operational","model_runs":{"ifs":iso(i_run),other:iso(other_run)},"valid_utc":iso(t),"interval_start_utc":iso(t-timedelta(hours=duration)),"interval_hours":duration,"spacing":.25,"lon":LON.tolist(),"lat":LAT.tolist(),"fields":{"ifs_snow_water_mm":clean(a),"other_snow_water_mm":clean(b)},"method":"native snowfall water equivalent in mm, not snow cover depth","metadata":meta}
        pending.append((name,data));frames.append({"file":name,"valid_utc":data["valid_utc"],"interval_start_utc":data["interval_start_utc"],"interval_hours":duration,"other_model":other})
        print("SNOW VERIFIED",duration,other,data["valid_utc"],float(a.max()),float(b.max()),flush=True)
    for h in ends:
        a=amount(im,h,3)
        ih=h+offset
        if a is not None and h in ie and native.get(ih) and native.get(ih-3):
            b=native[ih][0]-native[ih-3][0]
            add(h,3,b,a,"icon-eu",icon_run,{"icon_end":native[ih][1],"icon_start":native[ih-3][1],"ifs_start_step":im[h][1],"ifs_end_step":h})
        if h%6:continue
        # IFS may expose a 3h accumulation rather than a since-start total. Sum exact adjacent windows.
        a=amount(im,h,6)
        if a is None:
            x,y=amount(im,h,3),amount(im,h-3,3)
            if x is not None and y is not None:a=x+y
        if a is None:continue
        if h in ie and native.get(ih) and native.get(ih-6):
            b=native[ih][0]-native[ih-6][0]
            add(h,6,b,a,"icon-eu",icon_run,{"icon_end":native[ih][1],"icon_start":native[ih-6][1],"ifs_end_step":h})
        elif aifs_run:
            ah=int((i_run+timedelta(hours=h)-aifs_run).total_seconds()/3600)
            b=amount(am,ah,6)
            if b is not None:add(h,6,b,a,"aifs",aifs_run,{"aifs_start_step":am[ah][1],"aifs_end_step":ah,"ifs_end_step":h})
    if not any(f["interval_hours"]==3 for f in frames) or not any(f["interval_hours"]==6 for f in frames):raise ValueError("No compatible three and six hour snow data")
    OUT.mkdir(parents=True,exist_ok=True)
    for name,data in pending:(OUT/name).write_text(json.dumps(data,separators=(",",":"),allow_nan=False))
    (OUT/"latest.json").write_text(json.dumps({"schema":1,"status":"pilot_not_operational","ifs_run_utc":iso(i_run),"icon_run_utc":iso(icon_run),"aifs_run_utc":iso(aifs_run) if aifs_run else None,"frames":frames},separators=(",",":")))
if __name__=="__main__":main()
