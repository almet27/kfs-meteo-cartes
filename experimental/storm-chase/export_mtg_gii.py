#!/usr/bin/env python3
"""Isolated MTG-GII regional export. Native centres only, no interpolation.
Cloud-free threshold is a provisional KFS display filter, not an EUMETSAT
quality certification. Overall product indicators are retained without decoding.
"""
import argparse, io, json, os, zipfile
from datetime import datetime, timedelta, timezone
from itertools import islice
from pathlib import Path
import numpy as np
from netCDF4 import Dataset
import eumdac

COLLECTION="EO:EUM:DAT:0683"
LIMIT=64*1024*1024
BOUNDS=[-6,41,10,52]
FIELDS=("lifted_index","k_index","prec_water_total","prec_water_low","prec_water_mid","prec_water_high")
UNITS={k:("deg Celsius" if k.endswith("index") else "kg m-2") for k in FIELDS}
RANGES={"lifted_index":(-20,40),"k_index":(-30,70),**{k:(0,100) for k in FIELDS if not k.endswith("index")}}
def finite(a):
    return np.ma.asarray(a,dtype=float).filled(np.nan)

def crop(lat,lon,cloud,fields):
    lat,lon,cloud=map(finite,(lat,lon,cloud))
    if lat.ndim!=2 or lon.shape!=lat.shape or cloud.shape!=lat.shape:
        raise ValueError("incoherent geolocation")
    if any(finite(a).shape!=lat.shape for a in fields.values()):
        raise ValueError("incoherent field grid")
    w,s,e,n=BOUNDS
    mask=np.isfinite(lat)&np.isfinite(lon)&(lat>=s)&(lat<=n)&(lon>=w)&(lon<=e)
    if not mask.any():raise ValueError("empty regional geometry")
    c=cloud[mask]
    good=np.isfinite(c)&(c>=50)&(c<=100)
    output={"lat":np.round(lat[mask],5).tolist(),"lon":np.round(lon[mask],5).tolist(),
            "percent_cloud_free":[round(float(v),2) if np.isfinite(v) and 0<=v<=100 else None for v in c],
            "fields":{}}
    for k in FIELDS:
        a=finite(fields[k])[mask]
        valid=good&np.isfinite(a)
        lo,hi=RANGES[k]
        valid&=(a>=lo)&(a<=hi)
        output["fields"][k]={"unit":UNITS[k],"values":[round(float(v),2) if ok else None for v,ok in zip(a,valid)],
                             "valid_count":int(valid.sum())}
    return output

def self_test():
    lat=np.array([[48,48,48],[48,48,80.]])
    lon=np.array([[1,2,3],[4,5,6.]])
    cloud=np.array([[100,49,50],[np.nan,101,100.]])
    f={k:np.full(lat.shape,10.) for k in FIELDS}
    f["lifted_index"][0,2]=-5
    f["k_index"][0,2]=np.nan
    d=crop(lat,lon,cloud,f)
    assert len(d["lat"])==5
    assert d["fields"]["lifted_index"]["values"]==[10,None,-5,None,None]
    assert d["fields"]["k_index"]["valid_count"]==1
    assert d["percent_cloud_free"]==[100,49,50,None,None]
    assert d["fields"]["prec_water_total"]["unit"]=="kg m-2"
    print("Five synthetic regional/missing-value checks passed")

def utc(s):
    return datetime.strptime(str(s),"%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)

def decode(data,product,now):
    if zipfile.is_zipfile(io.BytesIO(data)):
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            members=[i for i in z.infolist() if i.filename.lower().endswith(".nc") and not i.is_dir()]
            if len(members)!=1 or members[0].file_size>LIMIT:raise ValueError("archive layout")
            with z.open(members[0]) as f:data=f.read(LIMIT+1)
    if len(data)>LIMIT:raise ValueError("product too large")
    with Dataset("sample.nc",mode="r",memory=data) as ds:
        start,end=utc(ds.time_coverage_start),utc(ds.time_coverage_end)
        if end-start!=timedelta(minutes=10) or end>now+timedelta(minutes=2) or now-end>timedelta(minutes=40):
            raise ValueError("stale or unexpected observation interval")
        names=("latitude","longitude","percent_cloud_free")+FIELDS
        if any(ds.variables[k].shape!=(1856,1856) for k in names):raise ValueError("unexpected source shape")
        for k in ("latitude","longitude"):
            if getattr(ds[k],"unit","")!="degrees":raise ValueError("coordinate units")
        for k in FIELDS:
            expected="deg Celsius" if k.endswith("index") else "kg/m2"
            if getattr(ds[k],"unit","")!=expected:raise ValueError("field units "+k)
        region=crop(ds["latitude"][:],ds["longitude"][:],ds["percent_cloud_free"][:],{k:ds[k][:] for k in FIELDS})
        quality={}
        for k in ("product_quality","product_completeness","product_timeliness"):
            v=ds.variables.get(k)
            if v is not None and v.size==1:
                a=finite(v[:]).reshape(-1)[0]
                quality[k]={"value":float(a) if np.isfinite(a) else None,"attributes":{n:str(v.getncattr(n))[:300] for n in v.ncattrs()}}
        attrs={k:{n:str(ds[k].getncattr(n))[:300] for n in ds[k].ncattrs()} for k in ("latitude","longitude","percent_cloud_free")+FIELDS}
    return {"schema":1,"experimental":True,"source":"EUMETSAT MTG FCI GII","collection":COLLECTION,
            "product":product,"observed_start_utc":start.isoformat(),"observed_end_utc":end.isoformat(),
            "generated_utc":now.isoformat(),"bounds_wsen":BOUNDS,"cloud_free_min_percent":50,
            "quality_interpretation":"unverified_scalar_flags; no operational use","quality":quality,
            "source_attributes":attrs,"native_centres":True,"interpolated":False,**region}

def main(out):
    key,secret=os.environ.get("EUMETSAT_CONSUMER_KEY",""),os.environ.get("EUMETSAT_CONSUMER_SECRET","")
    if not key or not secret:raise RuntimeError("credentials_not_configured")
    store=eumdac.DataStore(eumdac.AccessToken((key,secret)))
    now=datetime.now(timezone.utc)
    products=list(islice(store.get_collection(COLLECTION).search(dtstart=(now-timedelta(hours=2)).replace(tzinfo=None),dtend=now.replace(tzinfo=None)),60))
    if not products:raise RuntimeError("no_recent_products")
    product=sorted(products,key=str)[-1]
    with product.open() as stream:data=stream.read(LIMIT+1)
    doc=decode(data,str(product),datetime.now(timezone.utc))
    out.write_text(json.dumps(doc,separators=(",",":"),allow_nan=False))
    print(json.dumps({"product":doc["product"],"observed_end":doc["observed_end_utc"],"regional_centres":len(doc["lat"]),"valid_counts":{k:v["valid_count"] for k,v in doc["fields"].items()},"quality":doc["quality"],"source_attributes":doc["source_attributes"],"bytes":out.stat().st_size},allow_nan=False))
if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--self-test",action="store_true")
    p.add_argument("--output",type=Path)
    a=p.parse_args()
    if a.self_test:self_test()
    elif a.output:main(a.output)
    else:p.error("choose --self-test or --output")
