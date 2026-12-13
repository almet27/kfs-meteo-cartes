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
def main():
    table=Parallax(LUT)
    store=eumdac.DataStore(eumdac.AccessToken((os.environ["EUMETSAT_CONSUMER_KEY"],os.environ["EUMETSAT_CONSUMER_SECRET"])))
    products=list(islice(store.get_collection(COLLECTION).search(dtstart=START.replace(tzinfo=None),dtend=END.replace(tzinfo=None)),120))
    assert 0<len(products)<120
    out=Path("june26-li-night");out.mkdir(exist_ok=True)
    rows=[];seen=set()
    for product in sorted(products,key=str):
        name=str(product);m=PRODUCT_TIME.search(name);created=re.search(r"_C_EUMT_(\d{14})_",name)
        if not m or not created:continue
        utc=lambda s:datetime.strptime(s,"%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)
        begin,end=map(utc,m.groups());available=utc(created[1])
        if end<=START or begin>=END or available<end or end in seen:continue
        if not 570<=(end-begin).total_seconds()<=630:continue
        try:
            pts=decode_product(download_one(product),name)
            local=[]
            for p in pts:
                if not max(START.timestamp(),begin.timestamp())<=p["ts"]<min(END.timestamp(),end.timestamp()):continue
                lat,lon=table.correct(p["lat"],p["lon"],p["ts"])
                if BOUNDS[0]<=lon<=BOUNDS[2] and BOUNDS[1]<=lat<=BOUNDS[3]:
                    local.append({"id":p["id"],"lat":round(lat,5),"lon":round(lon,5),"ts":p["ts"]})
            assert len(local)<=20000
            file="li-"+end.strftime("%Y%m%d%H%M%S")+".json"
            doc={"schema":1,"case":"normandie-20260626-27","mode":"historical_observed","source":"EUMETSAT MTG LI LFL","kind":"optical_lightning_flash_not_ground_impact","parallax":METHOD,"start_utc":begin.isoformat(),"end_utc":end.isoformat(),"availability_utc":available.isoformat(),"points":local}
            (out/file).write_text(json.dumps(doc,separators=(",",":"),allow_nan=False))
            seen.add(end);rows.append({"file":file,"start_utc":doc["start_utc"],"end_utc":doc["end_utc"],"availability_utc":doc["availability_utc"],"count":len(local)})
            print("Decoded",end.isoformat(),"regional flashes",len(local),flush=True)
        except Exception as e:print("Skipped",end.isoformat(),type(e).__name__,flush=True)
    assert rows
    rows.sort(key=lambda r:r["end_utc"])
    cursor=START;covered=0;gap=0
    for r in rows:
        a=max(START,datetime.fromisoformat(r["start_utc"]));b=min(END,datetime.fromisoformat(r["end_utc"]))
        gap=max(gap,(a-cursor).total_seconds())
        if b>cursor:covered+=(b-max(a,cursor)).total_seconds();cursor=b
    gap=max(gap,(END-cursor).total_seconds())
    d={"schema":1,"case":"normandie-20260626-27","mode":"historical_observed","source":"EUMETSAT MTG LI LFL","bounds_wsen":BOUNDS,"start_utc":START.isoformat(),"end_utc":END.isoformat(),"coverage_fraction":round(covered/(END-START).total_seconds(),6),"max_gap_seconds":gap,"frames":rows}
    (out/"manifest.json").write_text(json.dumps(d,indent=2))
    print("Validated products",len(rows),"regional optical flashes",sum(r["count"] for r in rows),"coverage",d["coverage_fraction"],"max gap",gap,flush=True)
if __name__=="__main__":main()
