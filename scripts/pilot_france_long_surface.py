#!/usr/bin/env python3
"""Long-range France-domain pilot: paired native IFS/GFS, optional AIFS.
Only mutually valid six-hour windows; no inference of freezing totals."""
from datetime import datetime,timedelta,timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from concurrent.futures import ThreadPoolExecutor
import json,numpy as np
from ecmwf.opendata import Client
import build_france_neighbours_ifs as ef
from build_france_neighbours_gfs import read as gfsread,LON,LAT,iso

UTC=timezone.utc;OUT=Path("forecast-maps/france/neighbours-long-pilot")
def stamp(x):return datetime.fromisoformat(x.replace("Z","+00:00"))
def amt(rows,h):
    if h not in rows:return None
    a,start,typ=rows[h]
    if typ!="accum":return None
    if start==h-6:b=a
    elif start==0 and h-6 in rows and rows[h-6][1]==0:b=a-rows[h-6][0]
    else:return None
    if not np.isfinite(b).all() or np.min(b)<-.15:return None
    return np.maximum(b,0)
def clean(a):return [round(float(x),3) if np.isfinite(x) else None for x in np.asarray(a).reshape(-1)]
def grid(d,key):
    v=d.get("fields",{}).get(key)
    if not isinstance(v,list) or len(v)!=len(LAT)*len(LON) or any(x is None for x in v):return None
    a=np.asarray(v,float).reshape(len(LAT),len(LON))
    return a if np.isfinite(a).all() else None
def ifs_phase(n):
    return np.select([n==1,np.isin(n,[3,12]),np.isin(n,[5,6]),n==7,n==8],[61,66,71,68,100],default=-1)
def main():
    now=datetime.now(UTC)
    gc=stamp(json.loads(Path("forecast-maps/france/neighbours-gfs/latest.json").read_text())["run_utc"])
    iclient=Client(source="ecmwf",model="ifs",resol="0p25",maximum_retries=1,retry_after=5)
    ic=ef.utc(iclient.latest(stream="oper",type="fc",step=360,param="2t"))
    if not all(timedelta(0)<=now-r<timedelta(hours=30) for r in (ic,gc)):raise ValueError("Runs too old")
    offset=int((ic-gc).total_seconds()/3600)
    if offset%6:raise ValueError("Cycles not aligned")
    # Start slightly before day six for a continuous overlap with existing maps.
    ends=[h for h in range(132,361,6) if 6<=h+offset<=384]
    if len(ends)<35:raise ValueError("Insufficient long-range coverage")
    ef.STEPS=sorted(set(ends+[h-6 for h in ends]))
    with TemporaryDirectory() as td:
        tmp=Path(td)
        def collect(client,cycle,param,kind=None,optional=False):
            rows=ef.extract(client,cycle,param,tmp,optional)
            return ef.optional(rows,kind) if optional and kind else ef.convert(rows,kind) if kind else rows
        it=collect(iclient,ic,"2t","temperature")
        iu=collect(iclient,ic,"10u","speed")
        iv=collect(iclient,ic,"10v","speed")
        ip=collect(iclient,ic,"tp","water")
        ips=collect(iclient,ic,"ptype",optional=True)
        isnow=collect(iclient,ic,"sf","water",True)
        ig=collect(iclient,ic,"10fg6","speed",True)
        if not ig:ig=collect(iclient,ic,"10fg","speed",True)
        cape=collect(iclient,ic,"mucape","cape",True)
        ac=None;at={};au={};av={};ap={};asnow={}
        try:
            aclient=Client(source="ecmwf",model="aifs-single",resol="0p25",maximum_retries=1,retry_after=5)
            ac=ef.utc(aclient.latest(stream="oper",type="fc",step=360,param="2t"))
            if not timedelta(0)<=now-ac<timedelta(hours=30):raise ValueError("AIFS stale")
            offa=int((ic-ac).total_seconds()/3600)
            ea=[h+offa for h in ends if 6<=h+offa<=360]
            ef.STEPS=sorted(set(ea+[h-6 for h in ea]))
            if ef.STEPS:
                at=collect(aclient,ac,"2t","temperature",True)
                au=collect(aclient,ac,"10u","speed",True)
                av=collect(aclient,ac,"10v","speed",True)
                ap=collect(aclient,ac,"tp","water",True)
                asnow=collect(aclient,ac,"sf","water",True)
        except Exception as e:print("AIFS optional",str(e)[:200],flush=True);ac=None;at={};au={};av={};ap={};asnow={}
    def fetch(h):
        try:return gfsread(gc,h+offset)
        except Exception as e:print("GFS frame unavailable",h,str(e)[:160],flush=True);return None
    with ThreadPoolExecutor(max_workers=4) as pool:g=dict(zip(ends,pool.map(fetch,ends)))
    pending=[];manifest=[]
    for h in ends:
        gd=g[h];t=ic+timedelta(hours=h)
        if not gd or stamp(gd["valid_utc"])!=t:continue
        gt,gw,gp=grid(gd,"t2m"),grid(gd,"wind"),grid(gd,"precip6h")
        pp=amt(ip,h)
        if gt is None or gw is None or gp is None or pp is None:continue
        if not np.isfinite(pp).all() or np.min(pp)<0 or np.min(gp)<0:continue
        fields={};sources={}
        def add(key,vals,names):
            arrays=[v for v in vals if v is not None]
            used=[n for v,n in zip(vals,names) if v is not None]
            if len(arrays)<2:return
            if any(not np.isfinite(a).all() for a in arrays):raise ValueError("Invalid native field")
            fields[key]=clean(np.mean(arrays,axis=0));sources[key]=used
        ah=int((t-ac).total_seconds()/3600) if ac else -1
        add("t2m",[it[h][0],gt,at[ah][0] if ah in at else None],["ifs","gfs","aifs"])
        add("wind",[np.hypot(iu[h][0],iv[h][0]),gw,np.hypot(au[ah][0],av[ah][0]) if ah in au and ah in av else None],["ifs","gfs","aifs"])
        asix=amt(ap,ah);sn1=amt(isnow,h);sn2=amt(asnow,ah)
        joint=asix is not None and sn1 is not None and sn2 is not None
        if joint:
            # AIFS and IFS may have independent packing or inconsistent precipitation
            # components at individual cells. Screen each source, not a whole frame.
            ok1=np.isfinite(pp)&np.isfinite(sn1)&(sn1>=0)&(pp>=0)&(sn1<=pp+.15)
            ok2=np.isfinite(asix)&np.isfinite(sn2)&(sn2>=0)&(asix>=0)&(sn2<=asix+.15)
            count=ok1.astype(int)+ok2.astype(int)
            denom=np.maximum(count,1)
            total=(np.where(ok1,pp,0)+np.where(ok2,asix,0))/denom
            snow=(np.where(ok1,np.minimum(sn1,pp),0)+np.where(ok2,np.minimum(sn2,asix),0))/denom
            if np.any(snow>total+1.e-9):raise ValueError("Invalid common balance")
            fields["precip6h"]=clean(np.where(count>0,total,np.nan))
            fields["snow_water6h"]=clean(np.where(count>0,snow,np.nan))
            fields["snow_total_members"]=clean(count)
            sources["precip6h"]=sources["snow_water6h"]=["ifs","aifs"]
            print("JOINT MASS",iso(t),int((count==2).sum()),int((count==1).sum()),int((count==0).sum()),flush=True)
        else:
            add("precip6h",[pp,gp,asix],["ifs","gfs","aifs"])
        # Phase only if native valid-time fields match; never classify the whole 6h accumulation.
        phase=gd.get("phase")
        if h in ips and isinstance(phase,list) and len(phase)==len(LON)*len(LAT) and all(v is not None for v in phase):
            ipt,unit,lead,typ=ips[h]
            if typ=="instant" and lead==h and np.isin(ipt,[0,1,3,5,6,7,8,12]).all():
                a=ifs_phase(ipt);b=np.asarray(phase).reshape(a.shape)
                if np.isin(b,[-1,61,66,68,71,100]).all():
                    fields["phase_at_valid"]=clean(np.where((a==b)&(a>0),a,-1));sources["phase_at_valid"]=["ifs","gfs"]
        if h in ig:
            v,start,typ=ig[h]
            if typ=="max" and start==h-6 and np.isfinite(v).all() and np.min(v)>=0:
                fields["ifs_gust6h"]=clean(v);sources["ifs_gust6h"]=["ifs"]
        if h in cape:
            v,start,typ=cape[h]
            if typ=="instant" and start==h and np.isfinite(v).all() and np.min(v)>=0:
                fields["ifs_mucape"]=clean(v);sources["ifs_mucape"]=["ifs"]
        name=f"long-{ic:%Y%m%d%H}-h{h:03}.json"
        data={"schema":1,"status":"pilot_not_operational","model_runs":{"ifs":iso(ic),"gfs":iso(gc),"aifs":iso(ac) if ac else None},"valid_utc":iso(t),"interval_start_utc":iso(t-timedelta(hours=6)),"lead":h,"interval_hours":6,"spacing":.25,"lon":LON.tolist(),"lat":LAT.tolist(),"fields":fields,"sources":sources,"method":"native fields; mean of listed models, exact matching timestamps; snow and total use identical IFS/AIFS valid samples and weights per point; no data if neither member is mass-consistent; snow_total_members reports 0/1/2; phase at validity only"}
        pending.append((name,data));manifest.append({"file":name,"valid_utc":data["valid_utc"],"fields":sorted(fields),"sources":sources})
        print("LONG",data["valid_utc"],sorted(fields),flush=True)
    if len(manifest)<35 or not all(k in manifest[-1]["fields"] for k in ("t2m","wind","precip6h")):raise ValueError("Incomplete long-range validation")
    OUT.mkdir(parents=True,exist_ok=True)
    for name,d in pending:(OUT/name).write_text(json.dumps(d,separators=(",",":"),allow_nan=False))
    (OUT/"latest.json").write_text(json.dumps({"schema":1,"status":"pilot_not_operational","model_runs":{"ifs":iso(ic),"gfs":iso(gc),"aifs":iso(ac) if ac else None},"interval_hours":6,"frames":manifest},separators=(",",":")))
if __name__=="__main__":main()
