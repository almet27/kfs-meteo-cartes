#!/usr/bin/env python3
"""KFS hourly sampled model maps. Provider hourly output, not native grids."""
import json, math, os, time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.parse import urlencode, parse_qs, urlsplit
from urllib.error import HTTPError
from kfs_weather_cache import ROOT as WEATHER_CACHE_ROOT, QuotaDeferred, cached, check_quota, record_quota
OUT=Path("forecast-maps/france/hourly-web")
MODELS={"arome":"meteofrance_arome_france","gfs":"gfs_global","ifs":"ecmwf_ifs025"}
# The API aliases below are mapped to their actual provider data domains.
MODEL_DOMAINS={"arome":("meteofrance_arome_france0025",),
               "gfs":("ncep_gfs013","ncep_gfs025"),
               "ifs":("ecmwf_ifs025",)}
SNOWLINE_DOMAINS=("dwd_icon_eu","ncep_gfs013","ncep_gfs025")
METADATA_BASE="https://api.open-meteo.com/data/"
AVAILABILITY_LAG=600  # Open-Meteo recommends 10 minutes for replica consistency.
HOURLY_BUDGET=6500.0  # conservative equivalent-call ceiling, this workflow only
BUDGET_FILE="hourly-web-budget-v1.json"
FIELDS=["temperature_2m","wind_speed_10m","wind_gusts_10m","precipitation","wind_direction_10m","weather_code"]
EXTRA_FIELDS=["rain","showers","snowfall","cape","visibility","snow_depth","relative_humidity_2m","dew_point_2m","cloud_cover_low"]
BASE_FIELDS=FIELDS+EXTRA_FIELDS
STORM_FIELDS=["convective_inhibition","vertical_velocity_700hPa","lightning_density"]
FIELDS=BASE_FIELDS+STORM_FIELDS+["cloud_cover"]
def get(url):
    with urlopen(Request(url,headers={"User-Agent":"KFS-Meteo-Hourly/1.0"}),timeout=40) as r:return json.load(r)
def model_metadata(domains,now=None):
    """Metadata requests do not consume forecast quota; fail closed if uncertain."""
    now=now or datetime.now(timezone.utc)
    ready={}
    for domain in domains:
        d=get(METADATA_BASE+domain+"/static/meta.json")
        run=d.get("last_run_initialisation_time")
        available=d.get("last_run_availability_time")
        if not isinstance(run,int) or not isinstance(available,int) or run<=0 or available<run:
            raise ValueError(f"{domain}: invalid run metadata")
        if available+AVAILABILITY_LAG>now.timestamp():
            raise ValueError(f"{domain}: model not fully available yet")
        if now.timestamp()-run>36*3600:
            raise ValueError(f"{domain}: metadata is older than 36 hours")
        ready[domain]={"initialisation_time":run,"availability_time":available}
    if "ncep_gfs013" in ready and "ncep_gfs025" in ready:
        if ready["ncep_gfs013"]["initialisation_time"]!=ready["ncep_gfs025"]["initialisation_time"]:
            raise ValueError("GFS submodels are on different runs; wait for consistency")
    return ready

def previous_snapshot(name):
    try:
        d=json.loads((OUT/(name+".json")).read_text())
        if d.get("schema")!=1: return None
        if name=="snowline":
            return d if len(d.get("massifs",[]))==6 else None
        return d if d.get("model")==name and len(d.get("points",[]))>=100 and len(d.get("rows",[]))==len(d["points"]) and d.get("times") else None
    except (OSError,ValueError,TypeError,KeyError):
        return None

def run_identity(sources):
    return {key:value['initialisation_time'] for key,value in sources.items()}

def needs_new_run(previous,available):
    """Only newer initialization times trigger downloads; never regress a model."""
    if not previous: return True
    stored=previous.get("source_runs")
    if isinstance(stored,dict) and set(stored)==set(available):
        try:
            old={key:int(value["initialisation_time"]) for key,value in stored.items()}
            new={key:int(value["initialisation_time"]) for key,value in available.items()}
        except (ValueError,TypeError,KeyError):
            return False
        return all(new[k]>=old[k] for k in new) and any(new[k]>old[k] for k in new)
    # Legacy snapshots lack a run fingerprint. Do not fetch an already available
    # run when the old snapshot was downloaded after its availability + grace.
    try:
        stamp=parse(previous["fetched_utc"]).timestamp()
    except (ValueError,TypeError,KeyError):
        return True
    return any(v["availability_time"]+AVAILABILITY_LAG>stamp for v in available.values())

def charge_forecast(url):
    """Persist conservative per-workflow budget before every forecast HTTP attempt."""
    check_quota()
    q=parse_qs(urlsplit(url).query)
    n=max(1,len(q.get("latitude",[""])[0].split(",")))
    fields=max(1,len(q.get("hourly",[""])[0].split(",")))
    cost=n*max(1.0,fields/10.0)
    day=datetime.now(timezone.utc).date().isoformat()
    path=WEATHER_CACHE_ROOT/BUDGET_FILE
    try:
        budget=json.loads(path.read_text())
        used=float(budget.get("used",0)) if budget.get("day")==day else 0.0
        if not numeric(used) or used<0: raise ValueError("invalid budget")
    except FileNotFoundError:
        used=0.0
    except (OSError,ValueError,TypeError,AttributeError) as e:
        raise QuotaDeferred("Budget ledger unavailable; forecasts retained") from e
    if used+cost>HOURLY_BUDGET:
        raise QuotaDeferred(f"Hourly workflow budget exhausted ({used:.0f}/{HOURLY_BUDGET:.0f}); preserve previous files")
    tmp=path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"day":day,"used":round(used+cost,3)}))
    tmp.replace(path)
    return get(url)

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
def build(name,code,pts,source_runs=None):
    check_quota()
    now=datetime.now(timezone.utc)
    start=now.replace(minute=0,second=0,microsecond=0)
    # Global models need a buffer for the three-hour publication cadence.
    # ARÔME has a finite native run horizon; unavailable trailing hours stay null.
    hours=168 if name!="arome" else 48
    times=[(start+timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M") for i in range(hours)]
    rows=[]
    elevations=[]
    for k in range(0,len(pts),25):
        part=pts[k:k+25]
        wanted=FIELDS if name=="ifs" else BASE_FIELDS+STORM_FIELDS[:2]+["cloud_cover"]
        q=urlencode({"latitude":",".join(str(p[1]) for p in part),"longitude":",".join(str(p[0]) for p in part),"models":code,"hourly":",".join(wanted),"forecast_hours":hours,"timezone":"GMT","wind_speed_unit":"kmh","precipitation_unit":"mm","cell_selection":"land"})
        def fetch_batch():
            try:return charge_forecast("https://api.open-meteo.com/v1/forecast?"+q)
            except HTTPError as e:
                # A provider/model may reject an optional variable. Retain the original
                # six fields rather than losing the complete timeline.
                if e.code==400:
                    fallback=urlencode({"latitude":",".join(str(p[1]) for p in part),"longitude":",".join(str(p[0]) for p in part),"models":code,"hourly":",".join(FIELDS[:6]),"forecast_hours":hours,"timezone":"GMT","wind_speed_unit":"kmh","precipitation_unit":"mm","cell_selection":"land"})
                    try:return charge_forecast("https://api.open-meteo.com/v1/forecast?"+fallback.replace(urlencode({"hourly":",".join(FIELDS[:6])}),urlencode({"hourly":",".join(BASE_FIELDS)})))
                    except HTTPError as err:
                        if err.code!=400:record_quota(err);raise
                        try:return charge_forecast("https://api.open-meteo.com/v1/forecast?"+fallback)
                        except HTTPError as err:record_quota(err);raise
                else:record_quota(e);raise
        def validate_batch(value):
            docs=[value] if isinstance(value,dict) else value
            if not isinstance(docs,list) or len(docs)!=len(part) or any(not isinstance(item,dict) or not item.get("hourly",{}).get("time") for item in docs):
                raise ValueError("Invalid forecast batch")
        identity={"model":code,"run":run_identity(source_runs or {}),"hour":start.isoformat(),"query":q}
        d=cached("hourly-web-run-v2",identity,fetch_batch,validate_batch)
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
    if source_runs:
        # Never label a download as one run if a source changed during retrieval.
        if run_identity(model_metadata(MODEL_DOMAINS[name]))!=run_identity(source_runs):
            raise ValueError("Model changed during download; previous file retained")
        doc["source_runs"]=source_runs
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
def build_snowline(source_runs=None):
    now=datetime.now(timezone.utc)
    def read(endpoint,model,fields):
        check_quota()
        q=urlencode({"latitude":",".join(str(p[2]) for p in SNOWLINE_MASSIFS),"longitude":",".join(str(p[1]) for p in SNOWLINE_MASSIFS),"hourly":fields,"models":model,"forecast_days":7,"timezone":"GMT","cell_selection":"land"})
        try:return charge_forecast("https://api.open-meteo.com/v1/"+endpoint+"?"+q)
        except HTTPError as e: record_quota(e);raise
    # Do not publish a partial replacement over a complete existing bulletin.
    icon=[];gfs=[]
    try: icon=read("dwd-icon","icon_eu","snowfall_height,precipitation")
    except Exception as e: print("snowline ICON unavailable:",str(e)[:180],flush=True)
    try: gfs=read("forecast","gfs_seamless","freezing_level_height,precipitation")
    except Exception as e: print("snowline GFS unavailable:",str(e)[:180],flush=True)
    if previous_snapshot("snowline") and (len(icon)!=len(SNOWLINE_MASSIFS) or len(gfs)!=len(SNOWLINE_MASSIFS)):
        raise ValueError("Incomplete new snowline; previous bulletin retained")
    doc=snowline_snapshot(icon,gfs,now)
    if source_runs and len(icon)==len(SNOWLINE_MASSIFS) and len(gfs)==len(SNOWLINE_MASSIFS):
        if run_identity(model_metadata(SNOWLINE_DOMAINS))!=run_identity(source_runs):
            raise ValueError("Snowline source changed during download; previous file retained")
        doc["source_runs"]=source_runs
    tmp=OUT/"snowline.tmp";tmp.write_text(json.dumps(doc,separators=(",",":"),allow_nan=False));tmp.replace(OUT/"snowline.json")
    print("snowline",len(doc["massifs"]),"massifs",flush=True)

def main():
    OUT.mkdir(parents=True,exist_ok=True)
    # A code push validates without spending forecast quota. Scheduled/manual
    # invocations inherit the persisted cooldown and daily budget.
    if os.environ.get("GITHUB_EVENT_NAME")=="push":
        print("KFS hourly: code push, no forecast downloads; next scheduled run checks metadata.",flush=True)
        return
    try: check_quota()
    except QuotaDeferred as e:
        print("KFS hourly deferred:",str(e),flush=True)
        return
    updated=0;skipped=0;pts=None;deferred=False
    for name in ("ifs","gfs","arome"):  # fund six-day global forecasts before regional extras
        code=MODELS[name]
        try:
            available=model_metadata(MODEL_DOMAINS[name])
            if not needs_new_run(previous_snapshot(name),available):
                print(name,"unchanged — no forecast request",flush=True);skipped+=1;continue
            if pts is None: pts=points()
            build(name,code,pts,available);updated+=1
        except QuotaDeferred as e:
            print(name,"deferred:",str(e)[:180],flush=True);deferred=True;break
        except Exception as e:print(name,"unavailable:",str(e)[:180],flush=True)
    if not deferred:
        try:
            available=model_metadata(SNOWLINE_DOMAINS)
            if needs_new_run(previous_snapshot("snowline"),available):
                build_snowline(available);updated+=1
            else:
                print("snowline unchanged — no forecast request",flush=True);skipped+=1
        except QuotaDeferred as e:
            print("snowline deferred:",str(e)[:180],flush=True);deferred=True
        except Exception as e:print("snowline unavailable:",str(e)[:180],flush=True)
    print(f"KFS hourly: {updated} updated, {skipped} unchanged; previous files retained on failures",flush=True)
    if not (updated or skipped or deferred):raise RuntimeError("No verified model available; previous files retained")
if __name__=="__main__":main()
