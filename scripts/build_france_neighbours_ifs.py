#!/usr/bin/env python3
"""KFS expanded-domain native ECMWF IFS inputs; exact 6h leads, 0.25 degree.
Separate source, never overwrite local KFS hourly products or synoptic weights.
"""
import json, tempfile
from pathlib import Path
from datetime import datetime, timedelta, timezone
import numpy as np
from ecmwf.opendata import Client
from eccodes import codes_grib_new_from_file, codes_get, codes_get_array, codes_release
UTC=timezone.utc
OUT=Path("forecast-maps/france/neighbours-ifs")
STEPS=list(range(6,145,6))
LON=np.arange(-9,13.51,.25)
LAT=np.arange(39.5,54.26,.25)
def iso(t):return t.isoformat().replace("+00:00","Z")
def utc(t):
    if not isinstance(t,datetime):t=datetime.fromisoformat(str(t).replace("Z","+00:00"))
    return t.replace(tzinfo=UTC) if t.tzinfo is None else t.astimezone(UTC)
def key(g,k,default=None):
    try:return codes_get(g,k)
    except Exception:return default
def extract(client,cycle,param,tmp,optional=False):
    path=tmp/(param+".grib2");out={}
    try:
        client.retrieve(date=cycle.strftime("%Y-%m-%d"),time=cycle.hour,stream="oper",type="fc",step=STEPS,param=param,target=str(path))
        with path.open("rb") as f:
            while (g:=codes_grib_new_from_file(f)) is not None:
                try:
                    step=int(key(g,"endStep",-1))
                    if step not in STEPS or step in out or key(g,"dataDate")!=int(cycle.strftime("%Y%m%d")) or key(g,"dataTime")!=cycle.hour*100:
                        raise ValueError("IFS run/lead mismatch")
                    ni,nj=int(key(g,"Ni")),int(key(g,"Nj"))
                    lat=np.asarray(codes_get_array(g,"latitudes")).reshape(nj,ni)
                    lon=(np.asarray(codes_get_array(g,"longitudes")).reshape(nj,ni)+180)%360-180
                    if not np.allclose(lat,lat[:,0,None]) or not np.allclose(lon,lon[0,None,:]):raise ValueError("Nonregular IFS grid")
                    yy=np.abs(lat[:,0,None]-LAT).argmin(axis=0);xx=np.abs(lon[0,:,None]-LON).argmin(axis=0)
                    if np.max(np.abs(lat[yy,0]-LAT))>1.e-5 or np.max(np.abs(lon[0,xx]-LON))>1.e-5:raise ValueError("IFS native grid mismatch")
                    values=np.asarray(codes_get_array(g,"values"),dtype=float).reshape(nj,ni)[np.ix_(yy,xx)]
                    values[(values==key(g,"missingValue",9999))|~np.isfinite(values)]=np.nan
                    if not np.isfinite(values).all():raise ValueError("Incomplete IFS coverage")
                    out[step]=(values,str(key(g,"units","")),int(key(g,"startStep",-1)),str(key(g,"stepType","")))
                finally:codes_release(g)
        if not optional and set(out)!=set(STEPS):raise ValueError("Incomplete native forecast steps")
        if optional and set(out)!=set(STEPS):print("Optional available steps",param,sorted(out),flush=True)
        return out
    except Exception as e:
        if not optional:raise
        print("Optional field unavailable",param,str(e)[:160],flush=True);return {}
    finally:path.unlink(missing_ok=True)
def convert(d,kind):
    out={}
    for step,(a,units,start,typ) in d.items():
        if kind=="temperature" and units=="K" and typ=="instant":a=a-273.15
        elif kind=="speed" and units in ("m s**-1","m s-1","m/s"):a=a*3.6
        elif kind=="water" and units in ("m","m of water equivalent") and typ=="accum":a=a*1000
        elif kind=="water" and units in ("kg m**-2","kg m-2","mm") and typ=="accum":pass
        elif kind=="cape" and units in ("J kg**-1","J kg-1") and typ=="instant":pass
        else:raise ValueError("Unexpected units/stepType "+kind+" "+units+" "+typ)
        out[step]=(a,start,typ)
    return out
def optional(d,kind):
    try:return convert(d,kind)
    except Exception as e:print("Optional conversion unavailable",kind,str(e)[:160],flush=True);return {}
def intervals(d):
    out={}
    for step in STEPS:
        if step not in d:continue
        a,start,typ=d[step]
        if start==step-6:diff=a
        elif start==0 and step>6 and step-6 in d and d[step-6][1]==0:diff=a-d[step-6][0]
        else:continue
        if np.min(diff)<-.15:continue
        out[step]=np.maximum(diff,0)
    return out
def main():
    now=datetime.now(UTC)
    client=Client(source="ecmwf",model="ifs",resol="0p25",maximum_retries=1,retry_after=5)
    cycle=utc(client.latest(stream="oper",type="fc",step=144,param="2t"))
    if not timedelta(0)<=now-cycle<timedelta(hours=24):raise ValueError("IFS run too old")
    OUT.mkdir(parents=True,exist_ok=True)
    index=OUT/"latest.json"
    if index.exists() and json.loads(index.read_text()).get("run_utc","")>=iso(cycle):return
    with tempfile.TemporaryDirectory() as t:
        tmp=Path(t)
        T=convert(extract(client,cycle,"2t",tmp),"temperature")
        U=convert(extract(client,cycle,"10u",tmp),"speed")
        V=convert(extract(client,cycle,"10v",tmp),"speed")
        P=intervals(convert(extract(client,cycle,"tp",tmp),"water"))
        S=intervals(optional(extract(client,cycle,"sf",tmp,True),"water"))
        C=optional(extract(client,cycle,"cape",tmp,True),"cape")
        G=optional(extract(client,cycle,"10fg6",tmp,True),"speed")
        if not G:G=optional(extract(client,cycle,"10fg",tmp,True),"speed")
        if not G:G=optional(extract(client,cycle,"10fg3",tmp,True),"speed")
    manifest={"schema":1,"model":"ifs","source":"ECMWF Open Data native 0.25 degree","run_utc":iso(cycle),"frames":[]}
    def clean(a):return [round(float(v),2) if np.isfinite(v) else None for v in a.reshape(-1)]
    tag=cycle.strftime("%Y%m%d%H")
    for step in STEPS:
        arr={"t2m":T[step][0],"wind":np.hypot(U[step][0],V[step][0])}
        if step in P:arr["precip6h"]=P[step]
        if step in S:arr["snow_water6h"]=S[step]
        if step in C:arr["cape"]=C[step][0]
        gust_period=None
        if step in G:
            arr["gust"]=G[step][0];gust_period={"start":G[step][1],"end":step,"type":G[step][2]}
        name=f"ifs-{tag}-h{step:03}.json"
        d={"schema":1,"model":"ifs","source":"ECMWF Open Data native","run_utc":iso(cycle),"valid_utc":iso(cycle+timedelta(hours=step)),
           "lead":step,"spacing":.25,"lon":LON.tolist(),"lat":LAT.tolist(),"fields":{k:clean(v) for k,v in arr.items()},
           "gust_period":gust_period,"precipitation_method":"native accumulation over previous six hours; snow water equivalent mm, not snow depth"}
        (OUT/name).write_text(json.dumps(d,separators=(",",":"),allow_nan=False))
        manifest["frames"].append({"file":name,"valid_utc":d["valid_utc"],"fields":sorted(arr)})
        print("Validated IFS",step,sorted(arr),flush=True)
    if len(P)<20:raise ValueError("Incomplete IFS precipitation intervals")
    tmp=index.with_suffix(".tmp");tmp.write_text(json.dumps(manifest,separators=(",",":")));tmp.replace(index)
    previous=sorted({p.name.split("-")[1] for p in OUT.glob("ifs-*-h*.json")})[-2:]
    for p in OUT.glob("ifs-*-h*.json"):
        if p.name.split("-")[1] not in previous:p.unlink()
if __name__=="__main__":main()
