#!/usr/bin/env python3
"""KFS hourly sampled model maps. Provider hourly output, not native grids."""
import json, math, time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.parse import urlencode
from urllib.error import HTTPError
from kfs_weather_cache import check_quota, record_quota
OUT=Path("forecast-maps/france/hourly-web")
MODELS={"arome":"meteofrance_arome_france","gfs":"gfs_global","ifs":"ecmwf_ifs025"}
FIELDS=["temperature_2m","wind_speed_10m","wind_gusts_10m","precipitation","wind_direction_10m","weather_code"]
EXTRA_FIELDS=["rain","showers","snowfall","cape","visibility","snow_depth","relative_humidity_2m","dew_point_2m","cloud_cover_low"]
BASE_FIELDS=FIELDS+EXTRA_FIELDS
STORM_FIELDS=["convective_inhibition","vertical_velocity_700hPa","lightning_density"]
FIELDS=BASE_FIELDS+STORM_FIELDS+["cloud_cover"]
def get(url):
    with urlopen(Request(url,headers={"User-Agent":"KFS-Meteo-Hourly/1.0"}),timeout=40) as r:return json.load(r)
def inside(x,y,ring):
    flag=False
    for a,b in zip(ring,ring[1:]+ring[:1]):
        if (a[1]>y)!=(b[1]>y) and x<(b[0]-a[0])*(y-a[1])/(b[1]-a[1])+a[0]:flag=not flag
    return flag
def points():
    geo=get("https://raw.githubusercontent.com/gregoiredavid/france-geojson/master/regions-version-simplifiee.geojson")
    polygons=[]
    for f in geo["features"]:
        if str(f["properties"]["code"]) not in {"11","24","27","28","32","44","52","53","75","76","84","93","94"}:continue
        g=f["geometry"];polygons.extend([g["coordinates"]] if g["type"]=="Polygon" else g["coordinates"])
    boxes=[(p,min(x[0] for x in p[0]),max(x[0] for x in p[0]),min(x[1] for x in p[0]),max(x[1] for x in p[0])) for p in polygons]
    pts=[]
    for j in range(17):
        lat=round(41.5+j*.58,3)
        for i in range(27):
            lon=round(-5.2+i*.58,3)
            if any(l<=lon<=r and b<=lat<=t and inside(lon,lat,p[0]) and not any(inside(lon,lat,h) for h in p[1:]) for p,l,r,b,t in boxes):
                pts.append([lon,lat])
    if len(pts)<100:raise RuntimeError("Coverage grid incomplete")
    return pts
def parse(v):
    return datetime.fromisoformat(v.replace("Z","+00:00")).replace(tzinfo=timezone.utc)
def numeric(v):return isinstance(v,(float,int)) and not isinstance(v,bool) and math.isfinite(v)
def build(name,code,pts):
    check_quota()
    now=datetime.now(timezone.utc)
    start=now.replace(minute=0,second=0,microsecond=0)
    # Global models need a buffer for the three-hour publication cadence.
    # ARÔME has a finite native run horizon; unavailable trailing hours stay null.
    hours=150 if name!="arome" else 48
    times=[(start+timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M") for i in range(hours)]
    rows=[]
    elevations=[]
    for k in range(0,len(pts),25):
        part=pts[k:k+25]
        wanted=FIELDS if name=="ifs" else BASE_FIELDS+STORM_FIELDS[:2]+["cloud_cover"]
        q=urlencode({"latitude":",".join(str(p[1]) for p in part),"longitude":",".join(str(p[0]) for p in part),"models":code,"hourly":",".join(wanted),"forecast_hours":hours,"timezone":"GMT","wind_speed_unit":"kmh","precipitation_unit":"mm","cell_selection":"land"})
        try:d=get("https://api.open-meteo.com/v1/forecast?"+q)
        except HTTPError as e:
            # A provider/model may reject an optional variable. Retain the original
            # six fields rather than losing the complete timeline.
            if e.code==400:
                fallback=urlencode({"latitude":",".join(str(p[1]) for p in part),"longitude":",".join(str(p[0]) for p in part),"models":code,"hourly":",".join(FIELDS[:6]),"forecast_hours":hours,"timezone":"GMT","wind_speed_unit":"kmh","precipitation_unit":"mm","cell_selection":"land"})
                try:d=get("https://api.open-meteo.com/v1/forecast?"+fallback.replace(urlencode({"hourly":",".join(FIELDS[:6])}),urlencode({"hourly":",".join(BASE_FIELDS)})))
                except HTTPError as err:
                    if err.code!=400:record_quota(err);raise
                    try:d=get("https://api.open-meteo.com/v1/forecast?"+fallback)
                    except HTTPError as err:record_quota(err);raise
            else:record_quota(e);raise
        if isinstance(d,dict):d=[d]
        if len(d)!=len(part):raise ValueError("Unexpected location count")
        for p,r in zip(part,d):
            h=r.get("hourly",{});index={t:i for i,t in enumerate(h.get("time",[]))}
            values=[]
            for t in times:
                idx=index.get(t)
                vals=[]
                for field in FIELDS:
                    a=h.get(field,[])
                    v=a[idx] if idx is not None and idx<len(a) else None
                    unit=r.get("hourly_units",{}).get(field)
                    expected={"rain":"mm","showers":"mm","snowfall":"cm","cape":"J/kg","visibility":"m","snow_depth":"m","relative_humidity_2m":"%","dew_point_2m":"°C","cloud_cover_low":"%","cloud_cover":"%","convective_inhibition":"J/kg","vertical_velocity_700hPa":"m/s"}.get(field)
                    vals.append(round(v,5 if field=="lightning_density" else 3 if field in ("snow_depth","vertical_velocity_700hPa") else 1) if numeric(v) and (expected is None or unit==expected) and (field!="cloud_cover" or 0<=v<=100) and (field!="lightning_density" or (v>=0 and isinstance(unit,str) and ("km" in unit or "flash" in unit))) else None)
                values.append(vals)
            rows.append(values)
            elevations.append(r.get('elevation') if numeric(r.get('elevation')) else None)
        time.sleep(.3)
    # Require broad temperature coverage for every advertised hour. Other fields remain null when missing.
    good=[i for i in range(len(times)) if sum(r[i][0] is not None for r in rows)>=len(pts)*.8]
    if len(good)<25 or not all(i in good for i in range(1,25)):raise ValueError("Insufficient hourly temperature coverage")
    doc={"schema":1,"model":name,"provider":"Open-Meteo","fetched_utc":now.isoformat(),"points":pts,"elevations":elevations,"times":[t+"Z" for t in times],"rows":rows,"fields":FIELDS,"grid_degrees":.58}
    tmp=OUT/(name+".tmp");tmp.write_text(json.dumps(doc,separators=(",",":"),allow_nan=False));tmp.replace(OUT/(name+".json"))
    print(name,len(pts),len(good),"hours", {f:sum(r[i][FIELDS.index(f)] is not None for r in rows for i in good) for f in STORM_FIELDS},flush=True)
# Small mountain snow-line bulletin: no full additional grid, retain prior snapshot on quota.
SNOWLINE_MASSIFS=[("Alpes",6.5,45.4,4800),("Pyrénées",1.3,42.7,3400),("Jura",6.2,46.6,1720),("Vosges",7.0,47.9,1424),("Massif central",2.7,45.2,1885),("Corse",9.1,42.3,2700)]
def snowline_snapshot(icon,gfs,now):
    if not isinstance(icon,list): icon=[]
    if not isinstance(gfs,list): gfs=[]
    if len(icon)!=len(SNOWLINE_MASSIFS) and len(gfs)!=len(SNOWLINE_MASSIFS): raise ValueError("Snowline source unavailable")
    result=[];valid_hours=0
    for i,(name,lon,lat,summit) in enumerate(SNOWLINE_MASSIFS):
        series={}
        for docs,field,source,offset in [(gfs,"freezing_level_height","gfs",300),(icon,"snowfall_height","icon",0)]:
            if len(docs)!=len(SNOWLINE_MASSIFS): continue
            doc=docs[i];h=doc.get("hourly",{});units=doc.get("hourly_units",{})
            f=field if field in h else field+"_gfs_seamless";p="precipitation" if "precipitation" in h else "precipitation_gfs_seamless"
            if units.get(f)!="m" or units.get(p)!="mm": continue
            for t,v,rain in zip(h.get("time",[]),h.get(f,[]),h.get(p,[])):
                if not numeric(v) or not -500<=v<=6500 or not numeric(rain): continue
                valid_hours+=1
                stamp=t+"Z"
                # Direct ICON snow line supersedes the global estimate, including dry hours.
                series.pop(stamp,None)
                alt=max(0,v-offset)
                if rain>=.1 and alt<summit:
                    series[stamp]=[int(math.floor(alt/100+.5)*100),source]
        result.append({"name":name,"lon":lon,"lat":lat,"values":series})
    if valid_hours<24*len(SNOWLINE_MASSIFS): raise ValueError("Snowline source incomplete or invalid")
    return {"schema":1,"fetched_utc":now.isoformat(),"massifs":result}
def build_snowline():
    now=datetime.now(timezone.utc)
    def read(endpoint,model,fields):
        check_quota()
        q=urlencode({"latitude":",".join(str(p[2]) for p in SNOWLINE_MASSIFS),"longitude":",".join(str(p[1]) for p in SNOWLINE_MASSIFS),"hourly":fields,"models":model,"forecast_days":7,"timezone":"GMT","cell_selection":"land"})
        try:return get("https://api.open-meteo.com/v1/"+endpoint+"?"+q)
        except HTTPError as e: record_quota(e);raise
    # Fetch the small mountain bulletin first and preserve a usable model if the other fails.
    icon=[];gfs=[]
    try: icon=read("dwd-icon","icon_eu","snowfall_height,precipitation")
    except Exception as e: print("snowline ICON unavailable:",str(e)[:180],flush=True)
    try: gfs=read("forecast","gfs_seamless","freezing_level_height,precipitation")
    except Exception as e: print("snowline GFS unavailable:",str(e)[:180],flush=True)
    doc=snowline_snapshot(icon,gfs,now)
    tmp=OUT/"snowline.tmp";tmp.write_text(json.dumps(doc,separators=(",",":"),allow_nan=False));tmp.replace(OUT/"snowline.json")
    print("snowline",len(doc["massifs"]),"massifs",flush=True)

def main():
    OUT.mkdir(parents=True,exist_ok=True);ok=0
    # The six mountain sites need only two small requests; full hourly grid failures must not block their publication.
    try:
        cached=json.loads((OUT/"snowline.json").read_text())
        age=(datetime.now(timezone.utc)-parse(cached["fetched_utc"])).total_seconds()
        fresh=cached.get("schema")==1 and len(cached.get("massifs",[]))==len(SNOWLINE_MASSIFS) and 0<=age<7200
    except (OSError,ValueError,TypeError,KeyError):fresh=False
    try:
        if not fresh: build_snowline()
        else: print("snowline already fresh",flush=True)
        ok+=1
    except Exception as e:print("snowline unavailable:",str(e)[:180],flush=True)
    try: pts=points()
    except Exception as e:
        if not ok:raise
        print("hourly grid unavailable:",str(e)[:180],flush=True);return
    for name,code in MODELS.items():
        try:build(name,code,pts);ok+=1
        except Exception as e:print(name,"unavailable:",str(e)[:180],flush=True)
    if not ok:raise RuntimeError("No fresh models; previous files retained")
if __name__=="__main__":main()
