#!/usr/bin/env python3
"""Qualify historical satellite products for L'Aigle, 14-15 August 2026.
Catalogue coverage and a real downloadable sample per collection; no synthetic weather.
"""
import os,json,io,zipfile
from datetime import datetime,timezone
from itertools import islice
from pathlib import Path
import eumdac
from netCDF4 import Dataset
START=datetime(2026,8,14,16,tzinfo=timezone.utc)
END=datetime(2026,8,15,6,tzinfo=timezone.utc)
COLLECTIONS={"gii":"EO:EUM:DAT:0683","lightning":"EO:EUM:DAT:0691"}
LIMIT=64*1024*1024
def inspect(product):
    with product.open() as stream: raw=stream.read(LIMIT+1)
    if len(raw)>LIMIT:raise ValueError("oversized sample")
    size=len(raw)
    if zipfile.is_zipfile(io.BytesIO(raw)):
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            members=[i for i in z.infolist() if i.filename.lower().endswith(".nc") and not i.is_dir()]
            if len(members)!=1 or members[0].file_size>LIMIT:raise ValueError("unexpected archive layout")
            with z.open(members[0]) as f:raw=f.read(LIMIT+1)
    if len(raw)>LIMIT:raise ValueError("oversized NetCDF")
    with Dataset("sample.nc",mode="r",memory=raw) as ds:
        fields=[]
        def walk(g):
            for name,v in g.variables.items():
                fields.append({"name":g.path.rstrip("/")+"/"+name,"shape":list(v.shape),"units":str(getattr(v,"units",getattr(v,"unit","")))[:100]})
            for child in g.groups.values():walk(child)
        walk(ds)
        return {"download_bytes":size,"coverage_start":str(getattr(ds,"time_coverage_start","")),"coverage_end":str(getattr(ds,"time_coverage_end","")),"variables":fields[:100]}
def main():
    key=os.environ["EUMETSAT_CONSUMER_KEY"];secret=os.environ["EUMETSAT_CONSUMER_SECRET"]
    store=eumdac.DataStore(eumdac.AccessToken((key,secret)))
    report={"schema":1,"case":"laigle-20260814-15","start_utc":START.isoformat(),"end_utc":END.isoformat(),"collections":{}}
    for name,cid in COLLECTIONS.items():
        row={"collection":cid}
        try:
            products=list(islice(store.get_collection(cid).search(dtstart=START.replace(tzinfo=None),dtend=END.replace(tzinfo=None)),400))
            ids=sorted(set(map(str,products)))
            row.update(catalogue_count=len(ids),truncated=len(products)==400,first=ids[0] if ids else None,last=ids[-1] if ids else None,product_ids=ids)
            if products:
                sample=sorted(products,key=str)[len(products)//2]
                row["sample_product"]=str(sample)
                try:row["sample"]=inspect(sample);row["status"]="sample_downloaded"
                except Exception as e:row["status"]="catalogue_only";row["sample_error"]=type(e).__name__
            else:row["status"]="no_products"
        except Exception as e:row["status"]="catalogue_error";row["error_type"]=type(e).__name__
        report["collections"][name]=row
        print(json.dumps({k:v for k,v in row.items() if k not in ("product_ids","sample")},ensure_ascii=False),flush=True)
    Path("laigle-archive-report.json").write_text(json.dumps(report,indent=2,ensure_ascii=False))
    if not any(r.get("status")=="sample_downloaded" for r in report["collections"].values()):raise SystemExit(1)
if __name__=="__main__":main()
