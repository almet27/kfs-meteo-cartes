#!/usr/bin/env python3
"""Read-only MTG-GII product inspection. Never publish grids or credentials."""
import os, json, io, zipfile
from datetime import datetime, timedelta, timezone
from itertools import islice
import numpy as np
from netCDF4 import Dataset
import eumdac

COLLECTION="EO:EUM:DAT:0683"
LIMIT=64*1024*1024
FIELDS={"lifted_index","k_index","prec_water_total","prec_water_low","prec_water_mid","prec_water_high"}

def inspect(data):
    if zipfile.is_zipfile(io.BytesIO(data)):
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            members=[i for i in z.infolist() if i.filename.lower().endswith(".nc") and not i.is_dir()]
            if len(members)!=1 or members[0].file_size>LIMIT:
                raise ValueError("unexpected NetCDF archive layout")
            with z.open(members[0]) as f:
                data=f.read(LIMIT+1)
    if len(data)>LIMIT:
        raise ValueError("product too large")
    result=[]
    with Dataset("sample.nc",mode="r",memory=data) as ds:
        def walk(group):
            for name,v in group.variables.items():
                entry={"path":group.path.rstrip("/")+"/"+name,"shape":list(v.shape),
                       "dimensions":list(v.dimensions),"units":str(getattr(v,"units","")),
                       "long_name":str(getattr(v,"long_name",""))[:200],
                       "standard_name":str(getattr(v,"standard_name",""))[:200]}
                for k in ("flag_meanings","flag_values","grid_mapping","coordinates","ancillary_variables"):
                    if k in v.ncattrs():entry[k]=str(getattr(v,k))[:500]
                if name.lower() in FIELDS and v.size<=5000000:
                    a=np.ma.asarray(v[:],dtype=float).filled(np.nan)
                    good=np.isfinite(a)
                    entry["valid_count"]=int(good.sum())
                    entry["total_count"]=int(a.size)
                    if good.any():
                        entry["min"]=float(a[good].min())
                        entry["max"]=float(a[good].max())
                result.append(entry)
            for child in group.groups.values():walk(child)
        walk(ds)
        return {"variables":result[:180],"time_coverage_start":str(getattr(ds,"time_coverage_start","")),
                "time_coverage_end":str(getattr(ds,"time_coverage_end",""))}

def main():
    key=os.environ.get("EUMETSAT_CONSUMER_KEY","").strip()
    secret=os.environ.get("EUMETSAT_CONSUMER_SECRET","").strip()
    if not key or not secret:raise RuntimeError("credentials_not_configured")
    store=eumdac.DataStore(eumdac.AccessToken((key,secret)))
    now=datetime.now(timezone.utc).replace(tzinfo=None)
    products=list(islice(store.get_collection(COLLECTION).search(dtstart=now-timedelta(hours=2),dtend=now),60))
    if not products:raise RuntimeError("no_recent_products")
    product=sorted(products,key=str)[-1]
    with product.open() as stream:data=stream.read(LIMIT+1)
    if len(data)>LIMIT:raise ValueError("product too large")
    print(json.dumps({"collection":COLLECTION,"sample_product":str(product),"catalogue_sample_count":len(products),"bytes":len(data),**inspect(data)},allow_nan=False))
if __name__=="__main__":
    try:main()
    except Exception as e:
        print("MTG-GII inspection failed:",type(e).__name__)
        raise SystemExit(1)
