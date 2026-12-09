#!/usr/bin/env python3
"""Bounded ECMWF IFS Open Data integration smoke test, not a public forecast.

Download one fixed run/step at 0.25 degrees (global GRIB fields), sample
a few French locations, compute AGL using model orography at step zero.
Never mix runs or substitute missing pressure levels with zeros.
"""
import json
from datetime import timezone, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from ecmwf.opendata import Client
from eccodes import (codes_grib_new_from_file, codes_get, codes_grib_find_nearest,
                     codes_release)
from kfs_convective_expert import diagnose, number

POINTS={"Bourth":(48.77,0.81),"Lille":(50.63,3.06),"Bordeaux":(44.84,-0.58),
        "Lyon":(45.76,4.84),"Strasbourg":(48.58,7.75),"Marseille":(43.30,5.37)}
LEVELS=[1000,925,850,700,600,500,400,300]
SURFACE=["sp","2t","2d","10u","10v","100u","100v","mucape"]
PRESSURE=["z","t","u","v","q"]
STEP=24

def read_samples(path,run,step):
    fields={}
    with open(path,"rb") as f:
        while (gid:=codes_grib_new_from_file(f)) is not None:
            try:
                if int(codes_get(gid,"dataDate"))!=int(run.strftime("%Y%m%d")) or int(codes_get(gid,"dataTime"))!=run.hour*100:
                    raise ValueError("Mixed initialization")
                if int(codes_get(gid,"endStep"))!=step:
                    raise ValueError("Unexpected forecast step")
                name=codes_get(gid,"shortName")
                level=int(codes_get(gid,"level")) if codes_get(gid,"typeOfLevel")=="isobaricInhPa" else None
                key=(name,level)
                if key in fields:
                    raise ValueError("Duplicate field: "+str(key))
                values={}
                missing=float(codes_get(gid,"missingValue"))
                for city,(lat,lon) in POINTS.items():
                    sample=codes_grib_find_nearest(gid,lat,lon%360)[0]
                    x=float(sample["value"])
                    values[city]=x if number(x) and x!=missing and abs(x)<1e20 else None
                fields[key]=values
            finally:
                codes_release(gid)
    return fields

def main():
    client=Client(source="ecmwf",model="ifs",resol="0p25")
    run=client.latest(stream="oper",type="fc",step=STEP,param=["mucape"])
    run=run.replace(tzinfo=timezone.utc)
    base=dict(date=run.strftime("%Y%m%d"),time=run.hour,stream="oper",type="fc")
    with TemporaryDirectory() as tmp:
        def retrieve(name,step,params,**kw):
            path=str(Path(tmp)/name)
            client.retrieve(**base,step=step,param=params,target=path,**kw)
            return read_samples(path,run,step)
        surface=retrieve("surface.grib2",STEP,SURFACE,levtype="sfc")
        terrain=retrieve("terrain.grib2",0,["z"],levtype="sfc")
        profile=retrieve("profile.grib2",STEP,PRESSURE,levtype="pl",levelist=LEVELS)
        for fields,keys in ((surface,[(k,None) for k in SURFACE]),
                            (terrain,[("z",None)]),
                            (profile,[(k,p) for k in PRESSURE for p in LEVELS])):
            absent=set(keys)-set(fields)
            if absent: raise ValueError("Missing GRIB fields: "+str(sorted(absent)))
        results={}
        for city,coord in POINTS.items():
            def get(fields,key): return fields[key][city]
            def s(k): return get(surface,(k,None))
            sp=s("sp"); ground=get(terrain,("z",None))
            if not number(sp) or not number(ground) or sp<=0:
                raise ValueError("Missing terrain/surface pressure at "+city)
            surf={"p":sp/100,"t2":s("2t"),"td2":s("2d"),"u10":s("10u"),"v10":s("10v"),
                  "u100":s("100u"),"v100":s("100v"),"mucape":s("mucape")}
            rows=[]
            for p in LEVELS:
                z=get(profile,("z",p))
                if not number(z) or p>=surf["p"]:continue
                rows.append({"p":p,"z":(z-ground)/9.80665,
                             **{k:get(profile,(k,p)) for k in ("t","u","v","q")}})
            result=diagnose(surf,rows)
            if not number(result["mucape_jkg"]) or not number(result["shear_10m_6km_ms"]):
                raise ValueError("Core diagnostic unavailable at "+city)
            results[city]={"lat":coord[0],"lon":coord[1],"diagnostics":result,
                           "profile_levels":rows,"surface":surf}
    out={"schema":1,"source":"ECMWF IFS Open Data","resolution_deg":0.25,
         "run_utc":run.isoformat(),"valid_utc":(run+timedelta(hours=STEP)).isoformat(),
         "step_h":STEP,"experimental":True,"not_official_warning":True,"points":results}
    Path("orages-expert-pilot.json").write_text(json.dumps(out,indent=2,allow_nan=False)+"\n")
    print("KFS IFS real-data pilot: "+str(len(results))+" profiles validated")

if __name__=="__main__":
    main()
