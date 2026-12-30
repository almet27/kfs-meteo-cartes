"""Native DWD ICON-D2 graupel and explicit thunder codes, grouped for display only."""
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.request import urlopen, Request
from concurrent.futures import ThreadPoolExecutor
from tempfile import TemporaryDirectory
import json, numpy as np, subprocess
from PIL import Image, ImageDraw
from eccodes import codes_grib_new_from_file, codes_get, codes_get_array, codes_release
BASE="https://opendata.dwd.de/weather/nwp/v1/m/icon-d2/p"
OUT=Path("forecast-maps/france/hourly-web/icon-d2-convective.json")
def url(run,field,h):return f"{BASE}/{field}/r/{run:%Y-%m-%dT%H}%3A00/s/PT{h:03d}H00M.grib2"
def exists(run,h):
    try:
        for field in ("GRAU_GSP","WW"):
            with urlopen(Request(url(run,field,h),method="HEAD"),timeout=12) as r:
                if r.status!=200:return False
        return True
    except Exception:return False
def read(run,field,h,root):
    with urlopen(Request(url(run,field,h),headers={"User-Agent":"KFS-Meteo-ICON-D2"}),timeout=30) as f:raw=f.read(40_000_001)
    if len(raw)>40_000_000 or raw[:4]!=b"GRIB":raise ValueError("Invalid GRIB")
    p=root/f"{field}-{h:03d}.grib2";p.write_bytes(raw)
    with p.open("rb") as f:
        g=codes_grib_new_from_file(f)
        try:
            meta=(codes_get(g,"uuidOfHGrid"),codes_get(g,"numberOfDataPoints"))
            vals=np.asarray(codes_get_array(g,"values"))
            if field not in ("CLAT","CLON"):
                valid=run+timedelta(hours=h)
                assert (codes_get(g,"dataDate"),codes_get(g,"dataTime"),codes_get(g,"validityDate"),codes_get(g,"validityTime"))==(int(run.strftime("%Y%m%d")),run.hour*100,int(valid.strftime("%Y%m%d")),valid.hour*100)
                assert int(codes_get(g,"endStep"))==h
                if field=="GRAU_GSP":assert codes_get(g,"stepType")=="accum" and int(codes_get(g,"startStep"))==0 and codes_get(g,"units")=="kg m**-2"
                if field=="WW":assert codes_get(g,"stepType")=="instant" and codes_get(g,"units")=="Numeric"
            return vals,meta
        finally:codes_release(g);p.unlink(missing_ok=True)
def main():
    now=datetime.now(timezone.utc);anchor=now.replace(hour=now.hour//3*3,minute=0,second=0,microsecond=0)
    old=json.loads(OUT.read_text()) if OUT.exists() else {}
    run=end=None
    for lag in (0,3,6,9,12):
        r=anchor-timedelta(hours=lag)
        for e in (48,36):
            if exists(r,e):run,end=r,e;break
        if run:break
    if not run:return print("No complete fresh native run; preserve previous data")
    if old.get("run_utc") and datetime.fromisoformat(old["run_utc"])>run:return print("Preserve newer run")
    if old.get("run_utc")==run.isoformat() and len(old.get("frames",[]))>=end-1:return print("Run already published")
    with TemporaryDirectory() as temp:
        root=Path(temp)
        lat,m=read(run,"CLAT",0,root);lon,m2=read(run,"CLON",0,root);assert m==m2;lon=(lon+180)%360-180
        raw=subprocess.check_output(["curl","--max-time","25","-fsSL","https://kfs-meteo.fr/api/short-geography?kind=departements"])
        geo=json.loads(raw);assert len(geo["features"])>=90
        im=Image.new("1",(1601,1101));draw=ImageDraw.Draw(im)
        for f in geo["features"]:
            g=f["geometry"]
            for polygon in ([g["coordinates"]] if g["type"]=="Polygon" else g["coordinates"]):
                for j,ring in enumerate(polygon):
                    draw.polygon([((x+6)*100,(52-y)*100) for x,y in ring],fill=j==0)
        idx=np.flatnonzero((lon>=-6)&(lon<=10)&(lat>=41)&(lat<=52));ix=np.rint((lon[idx]+6)*100).astype(int);iy=np.rint((52-lat[idx])*100).astype(int);idx=idx[np.array(im)[iy,ix]]
        assert len(idx)>10000
        def fetch(key):
            field,h=key;a,meta=read(run,field,h,root);assert meta==m;return a[idx]
        def cluster(v,selected):
            groups={}
            for j in np.flatnonzero(selected):
                index=idx[j];key=(int(np.floor(lon[index]/.15)),int(np.floor(lat[index]/.15)))
                a=groups.setdefault(key,[0,-1,None]);a[0]+=1
                if v[j]>a[1]:a[1]=float(v[j]);a[2]=index
            return [[round(float(lon[a[2]]),4),round(float(lat[a[2]]),4),a[0],round(a[1],3)] for a in groups.values() if a[0]>=2]
        hours=list(range(1,end+1));keys=[(f,h) for h in hours for f in ("GRAU_GSP","WW") if h>1 or f=="GRAU_GSP"]
        with ThreadPoolExecutor(max_workers=8) as pool:values=dict(zip(keys,pool.map(fetch,keys)))
        frames=[]
        for h in hours[1:]:
            a,b=values["GRAU_GSP",h],values["GRAU_GSP",h-1];g=a-b;ww=values["WW",h]
            graupel=cluster(g,(g>=.05)&(g<=50)&(a>=0)&(a<5000)&(b>=0)&(b<5000))
            storm=cluster(np.where(ww==95,1,2),np.isin(ww,[95,96,99]))
            frames.append({"valid_utc":(run+timedelta(hours=h)).isoformat(),"graupel":graupel,"thunder":storm})
    doc={"schema":1,"model":"icon-d2","provider":"DWD Open Data","run_utc":run.isoformat(),"fetched_utc":datetime.now(timezone.utc).isoformat(),"interval":"preceding-hour","graupel_min_mm":.05,"grid_degrees":.15,"frames":frames}
    tmp=OUT.with_suffix(".tmp");tmp.write_text(json.dumps(doc,separators=(",",":"),allow_nan=False));tmp.replace(OUT);print("Validated",run,len(frames),"hourly frames")
if __name__=="__main__":main()
