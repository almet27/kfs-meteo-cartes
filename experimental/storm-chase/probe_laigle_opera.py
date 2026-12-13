#!/usr/bin/env python3
"""Read-only qualification of OPERA CIRRUS historical radar for Laigle."""
import requests,json,io,re
from urllib.parse import urlparse
import h5py
import numpy as np
from pyproj import CRS,Transformer
BASE="https://api.meteogate.eu/eu-eumetnet-weather-radar/collections/observations/locations/0-20010-0-OPERA"
def main():
    q={"datetime":"2026-08-14T22:00Z/2026-08-14T22:10Z","f":"CoverageJSON","standard_name":"DBZH","format":"ODIM"}
    r=requests.get(BASE,params=q,timeout=40)
    print("Historical query HTTP",r.status_code,flush=True)
    if r.status_code==204:raise SystemExit("No historical records")
    r.raise_for_status()
    d=r.json()
    print("Response keys",list(d) if isinstance(d,dict) else type(d).__name__,flush=True)
    urls=[]
    def walk(v):
        if isinstance(v,dict):
            for x in v.values():walk(x)
        elif isinstance(v,list):
            for x in v:walk(x)
        elif isinstance(v,str) and v.startswith("https://"):
            p=urlparse(v)
            if p.path.lower().endswith((".h5",".hdf5")) and ("20260814" in p.path or "/2026/08/14/" in p.path) and "DBZH" in p.path:
                urls.append(v)
    walk(d);urls=list(dict.fromkeys(urls))
    print("Historical HDF5 links",len(urls),flush=True)
    if not urls:
        print("Metadata sample",json.dumps(d)[:1800],flush=True)
        raise SystemExit(1)
    u=urls[0];print("Sample host/path",urlparse(u).hostname,urlparse(u).path,flush=True)
    b=bytearray()
    with requests.get(u,stream=True,timeout=(15,90)) as s:
        print("Sample HTTP",s.status_code,flush=True);s.raise_for_status()
        for chunk in s.iter_content(1024*1024):
            b.extend(chunk)
            if len(b)>100_000_000:raise ValueError("Oversized product")
    def simple(x):
        if isinstance(x,bytes):return x.decode(errors="replace")
        if isinstance(x,np.generic):return x.item()
        if isinstance(x,np.ndarray):return x.tolist()
        return x
    with h5py.File(io.BytesIO(b),"r") as f:
        for path in ["what","where","how","dataset1/what","dataset1/data1/what"]:
            if path in f:print(path,json.dumps({k:simple(v) for k,v in f[path].attrs.items()},default=str)[:5000],flush=True)
        def walk_h5(name,v):
            if isinstance(v,h5py.Dataset):print("Dataset",name,v.shape,str(v.dtype),flush=True)
        f.visititems(walk_h5)
        w=f["where"].attrs
        proj=CRS.from_user_input(simple(w["projdef"]))
        tr=Transformer.from_crs("EPSG:4326",proj,always_xy=True)
        x0,y0=tr.transform(float(w["UL_lon"]),float(w["UL_lat"]))
        x,y=tr.transform(.628,48.764)
        ix=int(np.floor((x-x0)/float(w["xscale"])));iy=int(np.floor((y0-y)/float(w["yscale"])))
        data=f["dataset1/data1/data"]
        print("Laigle grid index",iy,ix,"shape",data.shape,flush=True)
        assert 0<=iy<data.shape[0] and 0<=ix<data.shape[1]
        a=f["dataset1/data1/what"].attrs
        assert simple(a["quantity"])=="DBZH"
        crop=data[max(0,iy-100):iy+101,max(0,ix-100):ix+101]
        good=(crop!=a["nodata"])&(crop!=a["undetect"])
        dbz=crop.astype(float)*float(a["gain"])+float(a["offset"])
        print("Local sample valid detected pixels",int(good.sum()),"max dBZ",float(dbz[good].max()) if good.any() else None,flush=True)
if __name__=="__main__":main()
