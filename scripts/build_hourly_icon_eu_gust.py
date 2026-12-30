from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.request import urlopen, Request
from concurrent.futures import ThreadPoolExecutor
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo
import json, numpy as np
from scipy.spatial import cKDTree
from eccodes import codes_grib_new_from_file, codes_get, codes_get_array, codes_release

OUT = Path("forecast-maps/france/hourly-web/icon-eu-gust.json")
POINTS = Path("forecast-maps/france/hourly-web/icon-d2.json")
BASE = "https://opendata.dwd.de/weather/nwp/v1/m/icon-eu/p"
HOURS = list(range(25, 73))
NOW = datetime.now(timezone.utc)

def url(run, field, h):
    return f"{BASE}/{field}/r/{run:%Y-%m-%dT%H}%3A00/s/PT{h:03d}H00M.grib2"

def available(run):
    try:
        for field in ("VMAX_10M", "U_10M", "V_10M"):
            with urlopen(Request(url(run, field, HOURS[-1]), method="HEAD"), timeout=15) as r:
                if r.status != 200: return False
        return True
    except Exception: return False

def record(run, field, h, root):
    with urlopen(Request(url(run, field, h), headers={"User-Agent":"KFS-Meteo-ICON-EU"}), timeout=35) as r:
        raw = r.read(40_000_001)
    if len(raw)>40_000_000 or raw[:4]!=b"GRIB": raise ValueError(f"{field} {h}: invalid GRIB")
    p=root/f"{field}-{h:03d}.grib2"
    p.write_bytes(raw)
    with p.open("rb") as f:
        g=codes_grib_new_from_file(f)
        try:
            meta=(codes_get(g,"uuidOfHGrid"),codes_get(g,"numberOfDataPoints"))
            vals=np.asarray(codes_get_array(g,"values"))
            if field not in ("CLAT","CLON"):
                valid=run+timedelta(hours=h)
                assert (codes_get(g,"dataDate"),codes_get(g,"dataTime"),codes_get(g,"validityDate"),codes_get(g,"validityTime"))==(int(run.strftime("%Y%m%d")),run.hour*100,int(valid.strftime("%Y%m%d")),valid.hour*100)
                assert int(codes_get(g,"endStep"))==h
                units=codes_get(g,"units")
                if field in ("VMAX_10M","U_10M","V_10M"): assert units=="m s**-1"
                elif field=="T_2M": assert units=="K"; vals=vals-273.15
                elif field=="CLCT": assert units=="%"
                elif field=="WW": assert units=="Numeric"
                elif field=="TOT_PREC": assert units=="kg m**-2"
                if field=="VMAX_10M":
                    assert codes_get(g,"stepType")=="max" and int(codes_get(g,"startStep"))==h-1 and codes_get(g,"parameterNumber")==22
                    vals=vals*3.6
                elif field=="TOT_PREC":
                    assert codes_get(g,"stepType")=="accum" and int(codes_get(g,"startStep"))==0
                else:
                    assert codes_get(g,"stepType")=="instant"
            return vals,meta
        finally: codes_release(g); p.unlink(missing_ok=True)

def main():
    old=json.loads(OUT.read_text()) if OUT.exists() else {}
    anchor=NOW.replace(hour=NOW.hour//6*6,minute=0,second=0,microsecond=0)
    run=next((x for x in (anchor-timedelta(hours=h) for h in (0,6,12)) if available(x)),None)
    if not run:
        print("No complete fresh run; keep previous validated data.")
        return
    fields=["wind_gusts_10m","wind_direction_10m","temperature_2m","weather_code","cloud_cover","precipitation"]
    if old.get("run_utc")==run.isoformat() and old.get("fields")==fields and len(old.get("times",[]))==len(HOURS):
        print("Run already published.")
        return
    pts=np.asarray(json.loads(POINTS.read_text())["points"])
    assert pts.ndim==2 and pts.shape[1]==2 and len(pts)>=100
    with TemporaryDirectory() as tmp:
        root=Path(tmp)
        lat,m=record(run,"CLAT",0,root); lon,m2=record(run,"CLON",0,root); assert m==m2
        lon=(lon+180)%360-180
        mask=(lon>-6.7)&(lon<11)&(lat>40)&(lat<52.6)
        dist,idx=cKDTree(np.column_stack((lon[mask]*.68,lat[mask]))).query(np.column_stack((pts[:,0]*.68,pts[:,1])))
        assert np.max(dist)<.12
        def sample(h):
            vals=[]
            for field in ("VMAX_10M","U_10M","V_10M"):
                a,meta=record(run,field,h,root); assert meta==m
                vals.append(a[mask][idx])
            gust,u,v=vals
            assert np.isfinite(gust).all() and (gust>=0).all() and (gust<300).all()
            assert np.isfinite(u).all() and np.isfinite(v).all() and np.max(np.hypot(u,v))<100
            direction=(270-np.degrees(np.arctan2(v,u)))%360
            result=[[round(float(g),1),round(float(a),1) if speed>=.5 else None] for g,a,speed in zip(gust,direction,np.hypot(u,v))]
            if (run+timedelta(hours=h)).astimezone(ZoneInfo('Europe/Paris')).hour not in (3,9,15,21):
                return [r+[None]*4 for r in result]
            def weather(field,hour):
                a,meta=record(run,field,hour,root); assert meta==m
                return a[mask][idx]
            temp=weather('T_2M',h); ww=weather('WW',h); cloud=weather('CLCT',h)
            precip=weather('TOT_PREC',h)-weather('TOT_PREC',h-1)
            assert np.isfinite(temp).all() and ((temp>-80)&(temp<60)).all() and np.isfinite(precip).all() and (precip>=-.01).all() and (cloud>=0).all() and (cloud<=100).all()
            assert all(int(x) in (0,1,2,3,45,48,51,53,55,56,57,61,63,65,66,67,71,73,75,77,80,81,82,85,86,95,96) and x==int(x) for x in ww)
            return [r+[round(float(t),2),95 if int(w)==96 else int(w),round(float(c),1),round(max(0,float(p)),3)] for r,t,w,c,p in zip(result,temp,ww,cloud,precip)]
        with ThreadPoolExecutor(max_workers=8) as pool:
            columns=list(pool.map(sample,HOURS))
    doc={"schema":1,"model":"icon-eu","provider":"DWD Open Data","run_utc":run.isoformat(),"fetched_utc":datetime.now(timezone.utc).isoformat(),"wind_gust_interval":"preceding-hour","direction_basis":"instantaneous 10m wind at end of maximum gust hour","grid_degrees":.58,"native_grid_km":6.5,"points":pts.tolist(),"times":[(run+timedelta(hours=h)).isoformat() for h in HOURS],"fields":fields,"weather_basis":"DWD ICON-EU WW, 96 mapped to thunderstorm without hail; precipitation preceding-hour accumulation difference","rows":[[col[j] for col in columns] for j in range(len(pts))]}
    tmp=OUT.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc,separators=(",",":"),allow_nan=False))
    tmp.replace(OUT)
    print("Validated ICON-EU",run, len(pts),"points,",len(HOURS),"hours")

if __name__=="__main__":
    main()
