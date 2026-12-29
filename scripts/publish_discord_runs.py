#!/usr/bin/env python3
"""Publish native Z500/MSLP comparisons at identical validity directly to Discord.
No PNG commits and no Discord credentials in GitHub; short-lived GitHub OIDC.
"""
import argparse
import bz2
from contextlib import ExitStack
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
import time
from urllib.request import Request, urlopen
from urllib.parse import urlencode

AUDIENCE = "https://kfs-meteo-ia.alain-leprevost.workers.dev/api/discord-runs"
API = "https://kfs-meteo.fr/api/discord-runs"
PUBLISH_STEP = 24
MODELS = ("graphcast", "gfs", "aifs", "ifs", "kfs", "icon")
LABELS = {"graphcast":"GraphCast (IFS init.)","gfs":"GFS","aifs":"AIFS","ifs":"ECMWF IFS","kfs":"KFS","icon":"ICON-EU"}
SOURCES = {"graphcast":"NOAA/CIRA","gfs":"NOAA NCEP","aifs":"ECMWF Open Data","ifs":"ECMWF Open Data","icon":"DWD Open Data"}
START = datetime(2026,12,5,6,tzinfo=timezone.utc)
TOKEN = None
TOKEN_AT = 0

def iso(run):
    return run.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00","Z")

def token():
    global TOKEN, TOKEN_AT
    if TOKEN and time.monotonic()-TOKEN_AT<150:
        return TOKEN
    import urllib.parse
    url=os.environ["ACTIONS_ID_TOKEN_REQUEST_URL"]
    url+=("&" if "?" in url else "?")+urlencode({"audience":AUDIENCE})
    with urlopen(Request(url,headers={"Authorization":"Bearer "+os.environ["ACTIONS_ID_TOKEN_REQUEST_TOKEN"]}),timeout=15) as r:
        TOKEN=json.load(r)["value"]
    TOKEN_AT=time.monotonic()
    return TOKEN

def get_state(model):
    global TOKEN
    from urllib.error import HTTPError, URLError
    for attempt in range(3):
        try:
            with urlopen(Request(API+"?"+urlencode({"model":model}),headers={"Authorization":"Bearer "+token(),"User-Agent":"KFS-Meteo-RunPublisher/1.0"}),timeout=30) as r:
                return {(row["run"],int(row["step"])) for row in json.load(r)["sent"]}
        except HTTPError as e:
            print("Gateway status",model,e.code,flush=True)
            if e.code==401:
                TOKEN=None
            if e.code not in (401,408,429,500,502,503,504) or attempt==2:
                raise
            delay=5*(attempt+1)
            if e.code==429:
                try: delay=min(30,max(delay,float(e.headers.get("Retry-After",delay))))
                except ValueError: pass
        except (URLError,TimeoutError):
            if attempt==2:raise
            delay=5*(attempt+1)
        time.sleep(delay)
    raise RuntimeError("Unable to read authoritative sent state")

def head(url):
    from urllib.error import HTTPError, URLError
    try:
        with urlopen(Request(url,method="HEAD",headers={"User-Agent":"KFS-Meteo/1.0"}),timeout=8) as r:
            return r.status==200
    except HTTPError as e:
        if e.code not in (404,410):
            print("SOURCE_PROBE_HTTP",e.code,url.split("?")[0],flush=True)
    except (URLError,TimeoutError) as e:
        print("SOURCE_PROBE_NETWORK",url.split("?")[0],type(e).__name__,flush=True)
    return False

ECMWF_ROOTS = {
    "ecmwf": "https://data.ecmwf.int/forecasts/",
    "aws": "https://ecmwf-forecasts.s3.eu-central-1.amazonaws.com/",
    "google": "https://storage.googleapis.com/ecmwf-open-data/",
    "azure": "https://ai4edataeuwest.blob.core.windows.net/ecmwf/",
}
def ecmwf_probe(source,key):
    suffix=""
    if source=="azure":
        try:
            url="https://planetarycomputer.microsoft.com/api/sas/v1/token/ai4edataeuwest/ecmwf"
            with urlopen(Request(url,headers={"User-Agent":"KFS-Meteo/1.0"}),timeout=5) as r:
                suffix="?"+str(json.load(r)["token"]).lstrip("?")
        except Exception as exc:
            print("ECMWF_AZURE_TOKEN_UNAVAILABLE",type(exc).__name__,flush=True)
            return False
    url=ECMWF_ROOTS[source]+key
    return head(url+".index"+suffix) and head(url+".grib2"+suffix)

def ecmwf_first_source(model,run,step):
    key=f"{run:%Y%m%d}/{run:%H}z/{model}/0p25/oper/{run:%Y%m%d%H}0000-{step}h-oper-fc"
    pool=ThreadPoolExecutor(max_workers=4)
    futures={pool.submit(ecmwf_probe,source,key):source for source in ECMWF_ROOTS}
    try:
        for future in as_completed(futures):
            source=futures[future]
            try:
                if future.result():
                    print("ECMWF_FIRST_READY",model,iso(run),step,source,datetime.now(timezone.utc).isoformat(),flush=True)
                    return source
            except Exception as exc:
                print("ECMWF_PROBE_FAILURE",source,type(exc).__name__,flush=True)
        return None
    finally:
        pool.shutdown(wait=False,cancel_futures=True)

def ecmwf_ready(model,run,step):
    return ecmwf_first_source(model,run,step) is not None

# WMO Core deterministic HRES: public 0.5-degree GRIB2 fields.
# Official listing, not a guessed WMO bulletin identifier. Never use ENS files.
WMO_ROOT = "https://essential.ecmwf.int/ecpds/home/wmo/"
WMO_FIELDS = {"gh":"gh_500hPa","msl":"msl","t850":"t_850hPa"}
_WMO_LISTINGS = {}
_WMO_USED = set()

def wmo_supported(run,step):
    return step >= 0 and step % 24 == 0 and step <= (72 if run.hour in (6,18) else 240)

def wmo_files(run,step):
    if not wmo_supported(run,step): return {}
    import re
    directory=WMO_ROOT+run.strftime("%Y%m%d%H")+"0000/"
    now=time.monotonic()
    cached=_WMO_LISTINGS.get(directory)
    if cached and now-cached[0]<20:
        names=cached[1]
    else:
        try:
            with urlopen(Request(directory,headers={"User-Agent":"KFS-Meteo/1.0","Accept":"text/html"}),timeout=7) as r:
                body=r.read(2*1024*1024+1)
            if len(body)>2*1024*1024: raise ValueError("Oversized WMO listing")
            names=set(re.findall(r"A_[A-Z0-9]+ECMF[0-9]{6}_C_ECMF_[0-9]{14}_[A-Za-z0-9_]+_global_0p5deg_grib2[.]bin",body.decode("utf-8","replace")))
        except Exception as exc:
            print("WMO_LISTING_UNAVAILABLE",iso(run),type(exc).__name__,flush=True)
            names=set()
        _WMO_LISTINGS[directory]=(now,names)
    stamp=run.strftime("%Y%m%d%H")+"0000"
    lead="an" if step==0 else f"{step}h"
    result={}
    for key,field in WMO_FIELDS.items():
        suffix=f"_C_ECMF_{stamp}_{lead}_{field}_global_0p5deg_grib2.bin"
        found=[n for n in names if n.endswith(suffix)]
        if len(found)!=1: return {}
        result[key]=directory+found[0]
    return result

def wmo_ready(run,step):
    files=wmo_files(run,step)
    if len(files)!=len(WMO_FIELDS):return False
    with ThreadPoolExecutor(max_workers=3) as pool:
        ok=all(list(pool.map(head,files.values())))
    if ok:
        print("ECMWF_FIRST_READY ifs",iso(run),step,"wmo-core",datetime.now(timezone.utc).isoformat(),flush=True)
    return ok

def wmo_fields(run,step,temp):
    import xarray as xr
    from generate_kfs_consensus import grib_array
    files=wmo_files(run,step)
    if len(files)!=len(WMO_FIELDS):raise FileNotFoundError("Incomplete WMO Core fields")
    row={}
    for name,url in files.items():
        path=temp/f"wmo-{name}.grib2"
        try:
            with urlopen(Request(url,headers={"User-Agent":"KFS-Meteo/1.0"}),timeout=20) as r:
                data=r.read(4*1024*1024+1)
            if len(data)>4*1024*1024 or not data.startswith(b"GRIB") or not data.endswith(b"7777"):
                raise ValueError("Invalid WMO GRIB2 payload")
            path.write_bytes(data)
            with xr.open_dataset(path,engine="cfgrib",backend_kwargs={"indexpath":""}) as ds:
                if len(ds.data_vars)!=1:raise ValueError("WMO field not unique")
                a=next(iter(ds.data_vars.values()))
                expected={"gh":"gh","msl":"msl","t850":"t"}[name]
                if a.attrs.get("GRIB_shortName",a.name)!=expected:raise ValueError("Wrong WMO field")
                level={"gh":500,"t850":850}.get(name)
                if level is not None and ("isobaricInhPa" not in a.coords or float(a.isobaricInhPa.values)!=level):
                    raise ValueError("Wrong WMO pressure level")
                row[name]=grib_array(a,name,run,step)
        finally:path.unlink(missing_ok=True)
    _WMO_USED.add((run,step))
    print("ECMWF_FAST_VERIFIED ifs",iso(run),step,"wmo-core",flush=True)
    return {step:row}

def ifs_ready(run,step):
    # Race both public datasets: WMO must not delay an already available 0.25-degree file.
    if not wmo_supported(run,step):return ecmwf_ready("ifs",run,step)
    pool=ThreadPoolExecutor(max_workers=2)
    futures=[pool.submit(wmo_ready,run,step),pool.submit(ecmwf_ready,"ifs",run,step)]
    try:
        for future in as_completed(futures):
            try:
                if future.result():return True
            except Exception as exc:print("IFS_PROBE_FAILURE",type(exc).__name__,flush=True)
        return False
    finally:pool.shutdown(wait=False,cancel_futures=True)

def fast_ecmwf_fields(fetch,model,run,temp,step):
    if model=="ifs" and wmo_supported(run,step):
        try:
            if wmo_ready(run,step):return wmo_fields(run,step,temp)
        except Exception as exc:
            print("WMO_FALLBACK",iso(run),step,type(exc).__name__,flush=True)
    preferred=ecmwf_first_source(model,run,step)
    if preferred:
        from generate_kfs_consensus import _ecmwf_fields_from
        try:
            result=_ecmwf_fields_from(preferred,model,run,temp,(step,))
            print("ECMWF_FAST_VERIFIED",model,iso(run),step,preferred,flush=True)
            return result
        except Exception as exc:
            print("ECMWF_FAST_FALLBACK",preferred,type(exc).__name__,flush=True)
    return fetch(model,run,temp,(step,))

def gfs_ready(run,step):
    key=f"gfs.{run:%Y%m%d}/{run:%H}/atmos/gfs.t{run:%H}z.pgrb2.0p25.f{step:03}"
    # A mere index is not sufficient; the matching GRIB must be available.
    for root in ("https://nomads.ncep.noaa.gov/pub/data/nccf/com/gfs/prod/",
                 "https://noaa-gfs-bdp-pds.s3.amazonaws.com/"):
        url=root+key
        if head(url+".idx") and head(url):
            return True
    return False

def graphcast_url(run):
    return f"https://noaa-oar-mlwp-data.s3.amazonaws.com/GRAP_v100_IFS/{run:%Y/%m%d}/GRAP_v100_IFS_{run:%Y%m%d%H}_f000_f240_06.nc"

def icon_url(run,step,param,level=None):
    kind="pressure-level" if level else "single-level"
    suffix=f"_{level}" if level else ""
    return f"https://opendata.dwd.de/weather/nwp/icon-eu/grib/{run:%H}/{param}/icon-eu_europe_regular-lat-lon_{kind}_{run:%Y%m%d%H}_{step:03}{suffix}_{param.upper()}.grib2.bz2"

def horizon(model,run):
    if model=="graphcast": return 240
    if model=="icon": return 120
    if model=="ifs" and run.hour in (6,18): return 90
    return 360

def ifs_source(run,step):
    if run.hour in (6,18) and step>90:
        return (run-timedelta(hours=6),step+6) if step+6<=360 else None
    return run,step

def ready(model,run,step):
    if model=="graphcast":return head(graphcast_url(run))
    if model=="gfs":return gfs_ready(run,step)
    if model=="ifs":return ifs_ready(run,step)
    if model=="aifs":return ecmwf_ready("aifs-single",run,step)
    if model=="icon":return all(head(icon_url(run,step,p,l)) for p,l in (("pmsl",None),("fi",500),("t",850)))
    src=ifs_source(run,step)
    return gfs_ready(run,step) and ecmwf_ready("aifs-single",run,step) and (src is None or ifs_ready(*src))

def plan(model,sent):
    now=datetime.now(timezone.utc)
    spacing=12 if model=="graphcast" else 6
    base=now.replace(hour=now.hour//spacing*spacing,minute=0,second=0,microsecond=0)
    # Newest available run first; allow a late previous cycle until the next is available.
    for lag in range(3):
        run=base-timedelta(hours=lag*spacing)
        if run<START:continue
        missing=[s for s in range(PUBLISH_STEP,horizon(model,run)+1,PUBLISH_STEP) if (iso(run),s) not in sent]
        if not missing:
            if any(r==iso(run) for r,s in sent):return None
            continue
        if ready(model,run,missing[0]):
            return run,missing
        # Already publishing this cycle: do not go backwards if the next step is not yet there.
        if any(r==iso(run) for r,s in sent):return None
    return None

def comparison_candidates(model,run,step):
    spacing=12 if model=="graphcast" else 6
    for lag in range(1,4):
        age=lag*spacing
        old_run=run-timedelta(hours=age)
        old_step=step+age
        if old_step<=horizon(model,old_run):
            yield old_run,old_step

def post_pair(model,run,step,paths,previous=None,temperature=None,vertical=False,refresh=False,reorder=False):
    global TOKEN
    import requests
    if vertical and (model!="kfs" or previous is not None or temperature is not None or len(paths)!=1):
        raise ValueError("KFS vertical requires one verified composite")
    if (refresh or reorder) and not vertical or refresh and reorder:
        raise ValueError("KFS refresh and reorder require one exclusive vertical mode")
    if temperature is not None and (model!="kfs" or previous is not None):
        raise ValueError("KFS temperature pair cannot include a historical comparison")
    for attempt in range(4):
        delay=5*(attempt+1)
        try:
            with ExitStack() as opened:
                data={"model":model,"run":iso(run),"step":str(step),"format":"run-vertical-v1" if vertical else ("run-pair-v1" if temperature is not None else "run-comparison-v1")}
                if refresh:data["refresh"]="1"
                if reorder:data["reorder"]="1"
                files={"z500":("z500.png",opened.enter_context(paths[0].open("rb")),"image/png")}
                if temperature is not None:
                    files["t850"]=("t850.png",opened.enter_context(temperature.open("rb")),"image/png")
                if previous is not None:
                    old_run,old_step=previous
                    data.update(previous_run=iso(old_run),previous_step=str(old_step))
                    files["previous"]=("previous.png",opened.enter_context(paths[1].open("rb")),"image/png")
                r=requests.post(API,headers={"Authorization":"Bearer "+token(),"User-Agent":"KFS-Meteo-RunPublisher/1.0"},
                  data=data,files=files,timeout=60)
            if r.ok and r.json().get("sent"):
                ack=r.json()
                if ack.get("reordered"):
                    print("DISCORD_RUN_REORDERED",model,iso(run),step,ack.get("done"),"/",ack.get("total"),flush=True)
                else:
                    print("DISCORD_RUN_REFRESHED" if ack.get("refreshed") else "DISCORD_RUN_ALREADY_SENT" if ack.get("duplicate") else "DISCORD_RUN_SENT",model,iso(run),step,flush=True)
                return True
            if r.status_code==401:
                TOKEN=None
            elif r.status_code==409:
                # The gateway holds a lease or is recovering an earlier send.
                # Never advance without an authoritative acknowledgement.
                if not refresh and not reorder and (iso(run),step) in get_state(model):
                    print("DISCORD_RUN_ALREADY_SENT",model,iso(run),step,flush=True)
                    return True
                raise RuntimeError(f"Discord lease busy: {model} +{step}; next poll will resume")
            elif r.status_code==429:
                try: delay=min(60,max(delay,float(r.json().get("after",5))+1))
                except (ValueError,TypeError): pass
            elif r.status_code not in (408,500,502,503,504):
                raise RuntimeError(f"Discord gateway HTTP {r.status_code}: {r.text[:200]}")
            print("DISCORD_RETRY",model,step,r.status_code,attempt+1,flush=True)
        except (requests.Timeout,requests.ConnectionError) as e:
            print("DISCORD_NETWORK_RETRY",model,step,type(e).__name__,attempt+1,flush=True)
        if attempt<3:time.sleep(delay)
    raise RuntimeError(f"Discord send unconfirmed: {model} +{step}; next poll will resume")

def native_fields(model,run,step,tmp,stack,graph):
    import numpy as np
    import xarray as xr
    from generate_kfs_consensus import ecmwf_fields,gfs_fields,weights,load_skill,LON,LAT,FIELDS,regrid,unit,check_time
    from generate_graphcast_forecasts import pick,field,temperature,pressure,height
    if model in ("aifs","ifs","gfs"):
        data=gfs_fields(run,(step,))[step] if model=="gfs" else fast_ecmwf_fields(ecmwf_fields,"aifs-single" if model=="aifs" else "ifs",run,tmp,step)[step]
        return LON,LAT,data,("ECMWF WMO Core 0.5°" if model=="ifs" and (run,step) in _WMO_USED else SOURCES[model])
    if model=="kfs":
        inputs={"aifs-single":fast_ecmwf_fields(ecmwf_fields,"aifs-single",run,tmp,step)[step],"gfs":gfs_fields(run,(step,))[step]}
        src=ifs_source(run,step)
        age=0
        if src:
            inputs["ifs"]=fast_ecmwf_fields(ecmwf_fields,"ifs",src[0],tmp,src[1])[src[1]]
            age=int((run-src[0]).total_seconds()/3600)
        w,_,_=weights(step,inputs,age,run.hour in (6,18),load_skill(run))
        data={k:sum(w[m]*g[k] for m,g in inputs.items()).astype(np.float32) for k in FIELDS}
        return LON,LAT,data,("IFS -6h / " if age else "IFS / " if src else "")+"AIFS / GFS"
    if model=="graphcast":
        import fsspec
        if not graph:
            fs=fsspec.filesystem("https",client_kwargs={"trust_env":True})
            handle=stack.enter_context(fs.open(graphcast_url(run),"rb",block_size=1024*1024,cache_type="readahead"))
            ds=stack.enter_context(xr.open_dataset(handle,engine="h5netcdf",decode_times=True))
            lat=pick(ds,("latitude","lat"));lon=pick(ds,("longitude","lon"));t=pick(ds,("time","valid_time","forecast_time"))
            times=ds[t].values
            expected=np.datetime64(run.replace(tzinfo=None),"m")+np.arange(0,241,6).astype("timedelta64[h]")
            if not np.issubdtype(times.dtype,np.datetime64) or not np.array_equal(times.astype("datetime64[m]"),expected):
                raise ValueError("GraphCast run/validity mismatch")
            y=np.asarray(ds[lat].values);x=(np.asarray(ds[lon].values)+180)%360-180
            iy=np.flatnonzero((y>=28)&(y<=87));ix=np.flatnonzero((x>=-67)&(x<=42));ix=ix[np.argsort(x[ix])]
            if len(iy)<200 or len(ix)<400:raise ValueError("Incomplete GraphCast grid")
            graph.update(ds=ds,lat=lat,lon=lon,t=t,x=x[ix],y=y[iy],ix=ix,iy=iy)
        def get(names,lev=None):
            return field(graph["ds"],names,graph["lat"],graph["lon"],graph["t"],step,graph["iy"],graph["ix"],lev)
        data={"gh":height(*get(("z500","geopotential_500","geopotential_500hPa","gh500","z","geopotential","geopotential_height","gh"),500)),
              "msl":pressure(*get(("mslp","msl","prmsl","mean_sea_level_pressure","pressure_msl"))),
              "t850":temperature(*get(("t850","temperature_850","temperature_850hPa","t","temperature","air_temperature","tmp"),850))}
        return graph["x"],graph["y"],data,SOURCES[model]
    data={};grid=None
    for key,param,lev,convert in (("msl","pmsl",None,pressure),("gh","fi",500,height),("t850","t",850,temperature)):
        url=icon_url(run,step,param,lev)
        with urlopen(Request(url,headers={"User-Agent":"KFS-Meteo/1.0"}),timeout=45) as r:
            packed=r.read(15*1024*1024+1)
        if len(packed)>15*1024*1024:raise ValueError("ICON payload too large")
        path=tmp/f"{param}.grib2";path.write_bytes(bz2.decompress(packed))
        try:
            with xr.open_dataset(path,engine="cfgrib",backend_kwargs={"indexpath":""}) as ds:
                if len(ds.data_vars)!=1:raise ValueError("ICON field not unique")
                a=next(iter(ds.data_vars.values())).squeeze()
                check_time(a,run,step)
                x=(np.asarray(a.longitude.values)+180)%360-180;y=np.asarray(a.latitude.values)
                ix=np.argsort(x);iy=np.argsort(y)
                v=a.transpose("latitude","longitude").values[np.ix_(iy,ix)]
                if not np.isfinite(v).all():raise ValueError("Nonfinite ICON grid")
                if grid is None:grid=(x[ix],y[iy])
                elif not np.array_equal(grid[0],x[ix]) or not np.array_equal(grid[1],y[iy]):raise ValueError("ICON grids differ")
                data[key]=convert(v,unit(a))
        finally:path.unlink(missing_ok=True)
    return grid[0],grid[1],data,SOURCES[model]

def render_synoptic(model,run,step,x,y,data,source,path):
    import matplotlib.pyplot as plt
    import cartopy.crs as ccrs
    from kfs_atlas_z500 import render_z500
    extent=[max(-65,float(min(x))),min(40,float(max(x))),max(30,float(min(y))),min(85,float(max(y)))]
    fig=render_z500(x,y,data["gh"],data["msl"],LABELS[model],run,step,source)
    try:
        if model=="icon":fig.axes[0].set_extent(extent,crs=ccrs.PlateCarree())
        fig.savefig(path,dpi=110,facecolor=fig.get_facecolor())
    finally:plt.close(fig)

def render_comparison(model,run,step,tmp,stack,graphs):
    # The current map is mandatory. The comparison must never block its release.
    x,y,data,source=native_fields(model,run,step,tmp,stack,graphs.setdefault(run,{}))
    current=tmp/"z500.png"
    render_synoptic(model,run,step,x,y,data,source,current)
    for old_run,old_step in comparison_candidates(model,run,step):
        try:
            if not ready(model,old_run,old_step):continue
            x,y,data,source=native_fields(model,old_run,old_step,tmp,stack,graphs.setdefault(old_run,{}))
            previous=tmp/"previous.png"
            render_synoptic(model,old_run,old_step,x,y,data,source,previous)
            print("RUN_COMPARISON",model,iso(run),step,iso(old_run),old_step,flush=True)
            return [current,previous],(old_run,old_step)
        except Exception as exc:
            print("COMPARISON_SOURCE_UNAVAILABLE",model,iso(old_run),old_step,repr(exc)[:240],flush=True)
    print("RUN_COMPARISON_UNAVAILABLE",model,iso(run),step,flush=True)
    return [current],None


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--model",choices=MODELS,required=True)
    parser.add_argument("--plan",action="store_true")
    args=parser.parse_args()
    sent=get_state(args.model)
    job=plan(args.model,sent)
    if args.plan:
        print("NATIVE_PLAN",args.model,iso(job[0]) if job else "none",job[1][0] if job else "-",flush=True)
        with open(os.environ["GITHUB_OUTPUT"],"a") as out:out.write("ready="+str(bool(job)).lower()+"\n")
        return
    if job is None:
        print("No newly available native step",args.model);return
    run,steps=job
    with TemporaryDirectory() as d,ExitStack() as stack:
        tmp=Path(d);graph={};completed=0
        for step in steps:
            if completed>=12:break
            if completed and not ready(args.model,run,step):break
            try:
                paths,previous=render_comparison(args.model,run,step,tmp,stack,graph)
            except Exception as exc:
                raise RuntimeError(f"Native source/render failure {args.model} {iso(run)} +{step}; next poll will resume") from exc
            if not post_pair(args.model,run,step,paths,previous):break
            completed+=1
        print("Native run pairs published",args.model,iso(run),completed,flush=True)

if __name__=="__main__":
    main()
