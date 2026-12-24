#!/usr/bin/env python3
"""Native GFS context covering the KFS France map, separate from KFS synthesis.
NOAA 0.25 degree fields; exact forecast lead and valid time. No spatial extrapolation,
no Open-Meteo queries, no hourly accumulation inferred from 3/6h totals.
"""
import json, tempfile, time
from pathlib import Path
from datetime import datetime, timedelta, timezone
from urllib.request import Request, urlopen
from urllib.parse import urlencode
from concurrent.futures import ThreadPoolExecutor
import numpy as np
from eccodes import codes_grib_new_from_file, codes_get, codes_get_array, codes_release

OUT=Path("forecast-maps/france/neighbours-gfs")
UTC=timezone.utc
LON=np.arange(-9,13.51,.25)
LAT=np.arange(39.5,54.26,.25)
STEPS=list(range(6,145,6))
FIELDS=("t2m","wind","gust","precip","snow","freezing","cape")
BASE="https://nomads.ncep.noaa.gov/cgi-bin/filter_gfs_0p25.pl"
def get(g,k,default=None):
    try:return codes_get(g,k)
    except Exception:return default
def iso(t):return t.isoformat().replace("+00:00","Z")
def read(cycle,step):
    # NOAA's public AWS mirror serves the same native GRIB product. The NOMADS
    # subsetting service was returning HTTP 500, so fetch only selected messages
    # using verified byte offsets from the published inventory.
    url=f"https://noaa-gfs-bdp-pds.s3.amazonaws.com/gfs.{cycle:%Y%m%d}/{cycle:%H}/atmos/gfs.t{cycle.hour:02}z.pgrb2.0p25.f{step:03}"
    with urlopen(Request(url+".idx",headers={"User-Agent":"KFS Meteo regional forecast grid"}),timeout=30) as r:
        inventory=r.read(800_001).decode("ascii")
    if len(inventory)>800_000:raise ValueError("Oversized NOAA inventory")
    records=[]
    for line in inventory.splitlines():
        p=line.split(":")
        if len(p)>=6 and p[0].isdigit() and p[1].isdigit():records.append((int(p[1]),p[3],p[4],p[5]))
    if len(records)<100 or any(records[i][0]>=records[i+1][0] for i in range(len(records)-1)):raise ValueError("Invalid NOAA inventory")
    want={("TMP","2 m above ground"),("UGRD","10 m above ground"),("VGRD","10 m above ground"),("GUST","surface"),("PRATE","surface"),("APCP","surface"),("CRAIN","surface"),("CSNOW","surface"),("CFRZR","surface"),("CICEP","surface"),("CAPE","surface"),("ASNOW","surface")}
    chosen=[]
    for i,rec in enumerate(records[:-1]):
        if (rec[1],rec[2]) not in want:continue
        if rec[1]=="APCP" and f"{step-6}-{step} hour acc" not in rec[3]:continue
        chosen.append((rec[0],records[i+1][0]-1))
    if not 3<=len(chosen)<=22:raise ValueError("Unexpected selected messages")
    def message(pair):
        a,b=pair
        if b-a+1>12_000_000:raise ValueError("Oversized GRIB message")
        with urlopen(Request(url,headers={"Range":f"bytes={a}-{b}","User-Agent":"KFS Meteo regional forecast grid"}),timeout=45) as r:
            if r.status!=206:raise ValueError("Range not honoured")
            raw=r.read(b-a+2)
        if len(raw)!=b-a+1 or raw[:4]!=b"GRIB":raise ValueError("Invalid NOAA GRIB message")
        return raw
    with ThreadPoolExecutor(max_workers=4) as pool:
        raw=b"".join(pool.map(message,chosen))
    if len(raw)>100_000_000:raise ValueError("NOAA subset oversized")
    values={}; snow_interval=None
    with tempfile.TemporaryFile() as f:
        f.write(raw);f.seek(0)
        while (g:=codes_grib_new_from_file(f)) is not None:
            try:
                if get(g,"dataDate")!=int(cycle.strftime("%Y%m%d")) or get(g,"dataTime")!=cycle.hour*100 or get(g,"endStep")!=step:
                    raise ValueError("GRIB cycle/step mismatch")
                name=str(get(g,"shortName",""));level=get(g,"level");typ=get(g,"typeOfLevel");units=str(get(g,"units",""))
                key=None
                if name in ("2t","t") and typ=="heightAboveGround" and level==2 and units=="K":key="t"
                elif name in ("10u","u") and typ=="heightAboveGround" and level==10:key="u"
                elif name in ("10v","v") and typ=="heightAboveGround" and level==10:key="v"
                elif name in ("gust","10fg") and typ in ("surface","heightAboveGround") and get(g,"stepType")=="instant":key="gust"
                elif name in ("tp","apcp") and typ=="surface" and units in ("kg m**-2","kg m-2","mm") and get(g,"stepType")=="accum" and get(g,"startStep")==step-6:key="precip6h"
                elif name in ("prate","prr") and typ=="surface" and units in ("kg m**-2 s**-1","kg m-2 s-1","kg m**-2 s-1"):key="rate"
                elif name in ("crain","csnow","cfrzr","cicep") and typ=="surface":key=name
                elif name=="cape" and typ=="surface" and units in ("J kg**-1","J kg-1"):key="cape"
                elif name in ("asnow","sf") and typ=="surface" and units in ("m","m of snow"):key="snow"
                if not key:continue
                if key in ("u","v","gust") and units not in ("m s**-1","m s-1","m/s"):continue
                if key in ("t","u","v","rate","crain","csnow","cfrzr","cicep","cape") and get(g,"stepType")!="instant":continue
                if key=="snow":
                    if get(g,"stepType")!="accum":continue
                    snow_interval=int(get(g,"startStep",-1))
                    if snow_interval<0 or snow_interval>=step:continue
                lat=np.asarray(codes_get_array(g,"latitudes"));lon=(np.asarray(codes_get_array(g,"longitudes"))+180)%360-180
                a=np.asarray(codes_get_array(g,"values"),dtype=float);missing=get(g,"missingValue",9999)
                data=np.full((len(LAT),len(LON)),np.nan)
                xi=np.rint((lon-LON[0])/.25).astype(int);yi=np.rint((lat-LAT[0])/.25).astype(int)
                ok=(xi>=0)&(xi<len(LON))&(yi>=0)&(yi<len(LAT))&np.isfinite(a)&(a!=missing)
                data[yi[ok],xi[ok]]=a[ok]
                if not np.isfinite(data).all():continue
                values[key]=data
            finally:codes_release(g)
    if not all(k in values for k in ("t","u","v")):raise ValueError("Incomplete temperature/wind")
    arr={"t2m":values["t"]-273.15,"wind":np.hypot(values["u"],values["v"])*3.6}
    if "gust" in values:arr["gust"]=values["gust"]*3.6
    if "cape" in values:arr["cape"]=values["cape"]
    if "precip6h" in values:arr["precip6h"]=np.maximum(values["precip6h"],0)
    phase=None
    if "rate" in values:
        arr["precip"]=np.maximum(values["rate"]*3600,0)
        if all(k in values for k in ("crain","csnow","cfrzr","cicep")):
            flags=np.stack([values[k]>.5 for k in ("crain","csnow","cfrzr","cicep")])
            phase=np.where(flags.sum(axis=0)==1,np.array([61,71,66,100])[flags.argmax(axis=0)],np.where(flags.sum(axis=0)>1,68,-1))
            # Diagnostic freezing precipitation *rate*, only exclusive freezing rain.
            arr["freezing"]=np.where(phase==66,arr["precip"],np.where(phase==68,np.nan,0))
    if "snow" in values:arr["snow"]=np.maximum(values["snow"]*100,0)
    def clean(a):return [round(float(v),2) if np.isfinite(v) else None for v in a.reshape(-1)]
    return {"schema":1,"model":"gfs","source":"NOAA GFS native subset","run_utc":iso(cycle),
      "valid_utc":iso(cycle+timedelta(hours=step)),"lead":step,"spacing":.25,"lon":LON.tolist(),"lat":LAT.tolist(),
      "fields":{k:clean(v) for k,v in arr.items()},"phase":clean(phase) if phase is not None else None,
      "gust_period":{"start":step,"end":step,"type":"instant"} if "gust" in arr else None,
      "snow_start_utc":iso(cycle+timedelta(hours=snow_interval)) if "snow" in arr else None,
      "precipitation_method":"instantaneous PRATE in mm/h; categorical native rain/snow/freezing rain/ice pellets if present; never an hourly accumulation"}
def main():
    now=datetime.now(UTC)
    latest=now.replace(hour=now.hour//6*6,minute=0,second=0,microsecond=0)
    for n in range(5):
        cycle=latest-timedelta(hours=6*n)
        try:
            last=read(cycle,144)
            break
        except Exception as e:print("Run not fully available",iso(cycle),str(e)[:150],flush=True)
    else:raise RuntimeError("No complete native GFS cycle")
    OUT.mkdir(parents=True,exist_ok=True)
    index=OUT/"latest.json"
    if index.exists() and json.loads(index.read_text()).get("run_utc","")>=iso(cycle):return
    rows={144:last}
    for step in STEPS[:-1]:
        try:
            rows[step]=read(cycle,step)
            print("Validated",step,sorted(rows[step]["fields"]),flush=True)
        except Exception as e:print("Step unavailable",step,str(e)[:180],flush=True)
        time.sleep(1)
    if len(rows)<20 or not all(k in rows[144]["fields"] for k in ("t2m","wind")):raise RuntimeError("Incomplete native forecast; retain prior publication")
    tag=cycle.strftime("%Y%m%d%H")
    manifest={"schema":1,"model":"gfs","source":"NOAA native 0.25 degree","run_utc":iso(cycle),"frames":[]}
    for step,row in sorted(rows.items()):
        name=f"gfs-{tag}-h{step:03}.json"
        (OUT/name).write_text(json.dumps(row,separators=(",",":"),allow_nan=False))
        manifest["frames"].append({"file":name,"valid_utc":row["valid_utc"],"fields":sorted(row["fields"])})
    tmp=index.with_suffix(".tmp");tmp.write_text(json.dumps(manifest,separators=(",",":")));tmp.replace(index)
    # Retain exactly current and previous run for cache/clients, no other files touched.
    previous=sorted({p.name.split("-")[1] for p in OUT.glob("gfs-*-h*.json")})[-2:]
    for p in OUT.glob("gfs-*-h*.json"):
        if p.name.split("-")[1] not in previous:p.unlink()
if __name__=="__main__":main()
