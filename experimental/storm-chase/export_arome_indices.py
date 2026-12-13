#!/usr/bin/env python3
"""Independent ARÔME HD numeric grid prototype. No operational publication.
Native GRIB identity retained; 5x5 block means, not 1 km point values.
CIN optional, no fabricated LI or parcel type.
"""
import argparse
import json
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import numpy as np

def aggregate(a):
    a=np.asarray(a,dtype=np.float32)
    if a.ndim!=2 or min(a.shape)<5:
        raise ValueError("invalid shape")
    ny,nx=a.shape[0]//5,a.shape[1]//5
    b=a[:ny*5,:nx*5].reshape(ny,5,nx,5)
    valid=np.isfinite(b)
    n=valid.sum(axis=(1,3))
    total=np.where(valid,b,0).sum(axis=(1,3),dtype=np.float64)
    avg=np.divide(total,n,out=np.full((ny,nx),np.nan),where=n>=20)
    return [round(float(v),1) if np.isfinite(v) else None for v in avg.ravel()]

def energy_units(units):
    # Equivalent SI dimensions: J/kg = m²/s².
    u=str(units).lower().replace(" ","").replace("²","2").replace("⁻","-")
    return u in ("j/kg","jkg**-1","jkg^-1","jkg-1",
                 "m**2s**-2","m^2s^-2","m2s-2","m2/s2","m^2/s^2","m**2/s**2")

def self_test():
    a=np.full((10,10),400,dtype=np.float32)
    a[:5,:5]=np.nan
    a[:4,5]=np.nan
    assert aggregate(a)==[None,400.,400.,400.]
    a[4,5:7]=np.nan
    assert aggregate(a)==[None,None,400.,400.]
    assert aggregate(np.full((5,5),-50))==[-50.]
    for u in ("J/kg","J kg**-1","m**2 s**-2","m^2/s^2","m²/s²"):
        assert energy_units(u), u
    for u in ("unknown","K","m/s","J",""):
        assert not energy_units(u), u
    print("Three block-aggregation checks and SI-unit checks passed")

def generate(out):
    sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"scripts"))
    import generate_arome_initiation as native
    now=datetime.now(timezone.utc)
    anchor=now.replace(hour=now.hour//3*3,minute=0,second=0,microsecond=0)
    for age in range(5):
        run=anchor-timedelta(hours=age*3)
        h=max(1,int((now-run).total_seconds()//3600)+1)
        if native.exists(run,h,"SP2"):
            break
    else:
        raise RuntimeError("no recent SP2 package")
    # The existing decoder checks time, grid and ranges. Capture and validate
    # GRIB parameter identity and units before accepting its numeric array.
    original=native.identify
    metadata={}
    def identify(g,pkg):
        name=original(g,pkg)
        if name not in ("cape","cin"):
            return None
        units=str(native.key(g,"units",""))
        if not energy_units(units):
            raise ValueError(f"unexpected energy units: field={name}, units={units!r}, shortName={native.key(g,\'shortName\',\'\')}")
        metadata[name]={"short_name":str(native.key(g,"shortName","")),
                        "name":str(native.key(g,"name","")),
                        "units":units,
                        "type_of_level":str(native.key(g,"typeOfLevel","")),
                        "level":str(native.key(g,"level","")),
                        "discipline":native.key(g,"discipline"),
                        "category":native.key(g,"parameterCategory"),
                        "parameter":native.key(g,"parameterNumber")}
        return name
    native.identify=identify
    try:
        with TemporaryDirectory() as tmp:
            fields=native.fields(run,h,"SP2",tmp)
    finally:
        native.identify=original
    if "cape" not in fields:
        raise ValueError("CAPE absent")
    grids={}
    for k in ("cape","cin"):
        if k not in fields:
            continue
        a=fields[k]
        if a.shape!=(1101,1601):
            raise ValueError("unexpected crop")
        values=aggregate(a)
        grids[k]={"metadata":metadata[k],"values":values,
                  "coverage":round(sum(v is not None for v in values)/len(values),5)}
    doc={"schema":1,"experimental":True,"source":"Météo-France ARÔME HD SP2",
         "run_utc":run.isoformat(),"valid_utc":(run+timedelta(hours=h)).isoformat(),
         "generated_utc":datetime.now(timezone.utc).isoformat(),
         "resolution_degrees":.05,"native_resolution_degrees":.01,
         "origin_center":[-5.98,51.98],"width":320,"height":220,
         "row_order":"north_to_south","aggregation":"mean of 5x5 source points, >=20 valid",
         "fields":grids}
    out.write_text(json.dumps(doc,separators=(",",":"),allow_nan=False))
    print(json.dumps({"run":doc["run_utc"],"valid":doc["valid_utc"],
          "fields":{k:{"metadata":v["metadata"],"coverage":v["coverage"]} for k,v in grids.items()}}))

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--self-test",action="store_true")
    p.add_argument("--output",type=Path)
    a=p.parse_args()
    if a.self_test:self_test()
    elif a.output:generate(a.output)
    else:p.error("select --self-test or --output")
