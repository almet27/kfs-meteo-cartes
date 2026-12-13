#!/usr/bin/env python3
"""Historical optical flashes, original timestamps, no simulated or ground impacts."""
import os,sys,json,re,math
from pathlib import Path
from datetime import datetime,timezone,timedelta
from itertools import islice
import eumdac
sys.path.insert(0,str(Path("live-reference/foudre-li").resolve()))
import collect
from collect import COLLECTION,PRODUCT_TIME,download_one,decode_product,Parallax,LUT,METHOD
START=datetime(2026,6,26,16,tzinfo=timezone.utc)
END=START+timedelta(hours=14)
BOUNDS=[-1,47.5,2.5,50]

import io,zipfile,hashlib
import numpy as np
from netCDF4 import Dataset

def optical_metrics(blob,name):
    out={};body_index=0
    digest=hashlib.sha256(name.encode("utf-8")).hexdigest()[:16]
    with zipfile.ZipFile(io.BytesIO(blob)) as package:
        for info in package.infolist():
            filename=Path(info.filename).name.upper()
            if not filename.endswith(".NC") or "BODY" not in filename:continue
            if info.file_size>80000000:raise ValueError("Oversized BODY")
            with Dataset("LI-BODY",memory=package.read(info)) as ds:
                fields={"radiance":("radiance","mW.m-2.sr-1"),"duration_ms":("flash_duration","ms"),"events":("number_of_events",None),"groups":("number_of_groups",None)}
                values={}
                for key,(var,unit) in fields.items():
                    v=ds.variables.get(var)
                    if v is None or v.dimensions!=("flashes",) or (unit is not None and getattr(v,"units",None)!=unit):raise ValueError("Invalid metric "+var)
                    values[key]=v[:]
                n=len(ds.variables["latitude"])
                if any(len(v)!=n for v in values.values()):raise ValueError("Metric alignment")
                for i in range(n):
                    row={}
                    for key,v in values.items():
                        x=v[i]
                        row[key]=None if np.ma.is_masked(x) or not np.isfinite(x) or x<0 else float(x) if key=="radiance" else int(x)
                    out[digest+":"+str(body_index)+":"+str(i)]=row
            body_index+=1
    return out

def display_percentiles(usable):
    """Fixed episode-wide nearest ranks. Ties stay in the lower class."""
    values = np.quantile(usable, [.40, .75, .95, .99], method="inverted_cdf")
    return dict(zip(("p40", "p75", "p95", "p99"), values.tolist()))

def main():
    table=Parallax(LUT)
    store=eumdac.DataStore(eumdac.AccessToken((os.environ["EUMETSAT_CONSUMER_KEY"],os.environ["EUMETSAT_CONSUMER_SECRET"])))
    products=list(islice(store.get_collection(COLLECTION).search(dtstart=START.replace(tzinfo=None),dtend=END.replace(tzinfo=None)),120))
    assert 0<len(products)<120
    out=Path("june26-li-optical");out.mkdir(exist_ok=True)
    rows=[];seen=set()
    for product in sorted(products,key=str):
        name=str(product);m=PRODUCT_TIME.search(name);created=re.search(r"_C_EUMT_(\d{14})_",name)
        if not m or not created:continue
        utc=lambda s:datetime.strptime(s,"%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)
        begin,end=map(utc,m.groups());available=utc(created[1])
        if end<=START or begin>=END or available<end or end in seen:continue
        if not 570<=(end-begin).total_seconds()<=630:continue
        try:
            blob=download_one(product)
            pts=decode_product(blob,name)
            metrics=optical_metrics(blob,name)
            local=[]
            for p in pts:
                if not max(START.timestamp(),begin.timestamp())<=p["ts"]<min(END.timestamp(),end.timestamp()):continue
                lat,lon=table.correct(p["lat"],p["lon"],p["ts"])
                if BOUNDS[0]<=lon<=BOUNDS[2] and BOUNDS[1]<=lat<=BOUNDS[3]:
                    local.append({"id":p["id"],"lat":round(lat,5),"lon":round(lon,5),"ts":p["ts"],**metrics[p["id"]]})
            assert len(local)<=20000
            file="li-"+end.strftime("%Y%m%d%H%M%S")+".json"
            doc={"schema":1,"case":"normandie-20260626-27","mode":"historical_observed","source":"EUMETSAT MTG LI LFL","kind":"optical_lightning_flash_not_ground_impact","parallax":METHOD,"start_utc":begin.isoformat(),"end_utc":end.isoformat(),"availability_utc":available.isoformat(),"points":local}
            (out/file).write_text(json.dumps(doc,separators=(",",":"),allow_nan=False))
            seen.add(end);rows.append({"file":file,"start_utc":doc["start_utc"],"end_utc":doc["end_utc"],"availability_utc":doc["availability_utc"],"count":len(local)})
            print("Decoded",end.isoformat(),"regional flashes",len(local),flush=True)
        except Exception as e:print("Skipped",end.isoformat(),type(e).__name__,flush=True)
    assert len(rows)==85
    rows.sort(key=lambda r:r["end_utc"])
    cursor=START;covered=0;gap=0
    for r in rows:
        a=max(START,datetime.fromisoformat(r["start_utc"]));b=min(END,datetime.fromisoformat(r["end_utc"]))
        gap=max(gap,(a-cursor).total_seconds())
        if b>cursor:covered+=(b-max(a,cursor)).total_seconds();cursor=b
    gap=max(gap,(END-cursor).total_seconds())
    d={"schema":1,"case":"normandie-20260626-27","mode":"historical_observed","source":"EUMETSAT MTG LI LFL","bounds_wsen":BOUNDS,"start_utc":START.isoformat(),"end_utc":END.isoformat(),"coverage_fraction":round(covered/(END-START).total_seconds(),6),"max_gap_seconds":gap,"frames":rows}
    (out/"manifest.json").write_text(json.dumps(d,indent=2))
    all_points=[p for r in rows for p in json.loads((out/r["file"]).read_text())["points"]]
    usable=[p["radiance"] for p in all_points if p.get("radiance") is not None]
    assert len(usable)>0 and len(usable)>=.95*len(all_points)
    q=np.quantile(usable,[.2,.4,.6,.8]).tolist()
    print("OPTICAL_SUMMARY",json.dumps({"points":len(all_points),"radiance_valid":len(usable),"duration_valid":sum(p.get("duration_ms") is not None for p in all_points),"quintiles":q,"min":min(usable),"max":max(usable)}),flush=True)
    d["optical_metrics"]={"radiance_unit":"mW.m-2.sr-1","duration_unit":"ms","classification":"regional_event_quintiles","thresholds":q,"valid_count":len(usable),"display_percentiles":display_percentiles(usable)}
    (out/"manifest.json").write_text(json.dumps(d,indent=2))
    print("Validated products",len(rows),"regional optical flashes",sum(r["count"] for r in rows),"coverage",d["coverage_fraction"],"max gap",gap,flush=True)
if __name__=="__main__":main()
