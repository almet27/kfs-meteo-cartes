#!/usr/bin/env python3
"""Full-night historical GII extraction; distinct from real-time publication."""
import os,json,re
from datetime import datetime,timezone,timedelta
from pathlib import Path
from itertools import islice
import eumdac
import export_mtg_gii as gii
START=datetime(2026,8,14,16,tzinfo=timezone.utc)
END=START+timedelta(hours=14)
BOUNDS=[-1,47.5,2.5,50]
def main():
    gii.BOUNDS=BOUNDS
    store=eumdac.DataStore(eumdac.AccessToken((os.environ["EUMETSAT_CONSUMER_KEY"],os.environ["EUMETSAT_CONSUMER_SECRET"])))
    products=list(islice(store.get_collection(gii.COLLECTION).search(dtstart=START.replace(tzinfo=None),dtend=END.replace(tzinfo=None)),120))
    out=Path("laigle-gii-night");out.mkdir(exist_ok=True)
    rows=[];seen=set()
    for p in sorted(products,key=str):
        pid=str(p)
        m=re.search(r"_L2PF_OPE_(\d{14})_(\d{14})_",pid)
        if not m:continue
        end=gii.utc(m.group(2))
        if not START<=end<=END or end in seen:continue
        try:
            with p.open() as stream:raw=stream.read(gii.LIMIT+1)
            doc=gii.decode(raw,pid,end)
            assert datetime.fromisoformat(doc["observed_end_utc"])==end
            doc["generated_utc"]=datetime.now(timezone.utc).isoformat()
            doc["mode"]="historical_observed"
            doc["availability_utc"]=gii.utc(re.search(r"_C_EUMT_(\d{14})_",pid).group(1)).isoformat()
            assert datetime.fromisoformat(doc["availability_utc"])>=end
            doc["availability_basis"]="product identifier creation time; historical delivery latency unknown"
            name="gii-"+end.strftime("%Y%m%d%H%M")+".json"
            (out/name).write_text(json.dumps(doc,separators=(",",":"),allow_nan=False))
            row={"file":name,"observed_end_utc":doc["observed_end_utc"],"availability_utc":doc["availability_utc"],"centres":len(doc["lat"]),"valid_counts":{k:v["valid_count"] for k,v in doc["fields"].items()}}
            seen.add(end);rows.append(row);print(json.dumps(row),flush=True)
        except Exception as e:print("Skipped historical product",pid,type(e).__name__,flush=True)
    assert len(rows)>=6,"Do not replace pilot with insufficient data"
    rows.sort(key=lambda r:r["observed_end_utc"])
    (out/"manifest.json").write_text(json.dumps({"schema":1,"case":"laigle-20260814-15","mode":"historical_observed","start_utc":START.isoformat(),"end_utc":END.isoformat(),"bounds_wsen":BOUNDS,"frames":rows},indent=2))
    print("Validated historical GII frames:",len(rows),flush=True)
if __name__=="__main__":main()
