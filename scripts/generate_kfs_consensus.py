#!/usr/bin/env python3
"""KFS daily synoptic consensus, strict 00/12Z input cycle and atomic publication."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import argparse
import json
import math
import os

import numpy as np
import xarray as xr
import fsspec
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import cartopy.crs as ccrs
import cartopy.feature as cf
from ecmwf.opendata import Client
from herbie import Herbie
from generate_graphcast_forecasts import (
    BASE, CODE, pick, field, temperature, pressure, height,
)
from kfs_atlas_z500 import render_z500, STYLE_VERSION, NAVY, WHITE, EXTENT
from kfs_premium_palettes import KFS_T850_CMAP, KFS_T850_NORM, KFS_T850_LEVELS
from check_france_cycles import ecmwf_latest

ROOT = Path("forecast-maps/europe")
MANIFEST = ROOT / "kfs-model-metadata.json"
STEPS = tuple(range(24, 361, 24))
FIELDS = ("msl", "gh", "t850")
BASE_MODELS = ("ifs", "aifs-single", "gfs")
LON = np.arange(-67, 42.001, .25)
LAT = np.arange(28, 87.001, .25)
SCALES = {"msl": 12., "gh": 12., "t850": 5.}  # hPa, dam, degC
CONVERT = {"msl": pressure, "gh": height, "t850": temperature}
SITES = [(48.3904,-4.4861),(50.6292,3.0573),(48.8566,2.3522),
         (48.5734,7.7521),(47.2184,-1.5536),(47.3220,5.0415),
         (45.7772,3.0870),(45.7640,4.8357),(44.8378,-0.5792),
         (43.6047,1.4442),(43.2965,5.3698),(41.9192,8.7386),
         (63,-42),(65,-20),(38,-28),(52,-26),(62,16),(61,34),(55,-5),(42,-10)]


def stamp(run):
    return np.datetime64(run.replace(tzinfo=None), "s")


def utc(value):
    return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(timezone.utc)


def unit(a):
    return str(a.attrs.get("units", "")).lower().replace(" ", "").replace("**", "").replace("^", "").replace("°", "").replace("²", "2").replace("−", "-")


def check_time(a, run, step):
    for coord, expected in (("time", run), ("valid_time", run+timedelta(hours=step))):
        if coord not in a.coords or np.asarray(a[coord].values).size != 1:
            raise ValueError(f"Missing scalar {coord}")
        if np.asarray(a[coord].values).astype("datetime64[s]").reshape(-1)[0] != stamp(expected):
            raise ValueError(f"Incorrect {coord} at +{step}")


def regrid(x, y, v):
    x, y = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
    v = np.asarray(v, dtype=float)
    ix, iy = np.argsort(x), np.argsort(y)
    x, y, v = x[ix], y[iy], v[np.ix_(iy, ix)]
    if not (np.all(np.diff(x)>0) and np.all(np.diff(y)>0)):
        raise ValueError("Nonunique native coordinates")
    if x[0]>LON[0] or x[-1]<LON[-1] or y[0]>LAT[0] or y[-1]<LAT[-1]:
        raise ValueError("Insufficient grid coverage")
    if np.array_equal(x,LON) and np.array_equal(y,LAT):
        result=v
    else:
        result=xr.DataArray(v, coords={"lat":y,"lon":x}, dims=("lat","lon")).interp(lat=LAT,lon=LON).values
    if not np.isfinite(result).all():
        raise ValueError("Nonfinite interpolated grid")
    return result.astype(np.float32)


def grib_array(a, name, run, step):
    a=a.squeeze()
    check_time(a,run,step)
    x=(np.asarray(a.longitude.values)+180)%360-180
    y=np.asarray(a.latitude.values)
    ix=np.flatnonzero((x>=LON[0]-.5)&(x<=LON[-1]+.5))
    iy=np.flatnonzero((y>=LAT[0]-.5)&(y<=LAT[-1]+.5))
    v=a.isel(latitude=iy,longitude=ix).transpose("latitude","longitude").values
    return regrid(x[ix],y[iy],CONVERT[name](v,unit(a)))


def ecmwf_fields(model, run, temp):
    client=Client(source="ecmwf",model=model,resol="0p25",maximum_retries=2,retry_after=5)
    result={step:{} for step in STEPS}
    for name,param,var,level in (("msl","msl","msl",None),("gh","gh","gh",500),("t850","t","t",850)):
        path=temp/f"{model}-{name}.grib2"
        opt={"levelist":level} if level else {}
        try:
            client.retrieve(date=run.strftime("%Y-%m-%d"),time=run.hour,stream="oper",type="fc",
                            step=list(STEPS),param=param,target=str(path),**opt)
            with xr.open_dataset(path,engine="cfgrib",backend_kwargs={"indexpath":""}) as ds:
                a=ds[var]
                if "step" not in a.dims:
                    raise ValueError("Missing daily steps")
                leads=np.asarray(a.step.values).astype("timedelta64[h]").astype(int)
                if set(leads)!=set(STEPS) or len(leads)!=len(STEPS):
                    raise ValueError("Incomplete ECMWF run")
                for step in STEPS:
                    row=a.isel(step=int(np.flatnonzero(leads==step)[0]))
                    result[step][name]=grib_array(row,name,run,step)
        finally:
            path.unlink(missing_ok=True)
    return result


def gfs_fields(run):
    result={}
    for step in STEPS:
        h=Herbie(run.replace(tzinfo=None),model="gfs",product="pgrb2.0p25",fxx=step,verbose=False)
        row={}
        for name,pattern in (("msl",":PRMSL:mean sea level:"),("gh",":HGT:500 mb:"),("t850",":TMP:850 mb:")):
            ds=h.xarray(pattern,remove_grib=True)
            if not isinstance(ds,xr.Dataset) or len(ds.data_vars)!=1:
                raise ValueError(f"GFS field not unique: {name} +{step}")
            try:
                row[name]=grib_array(next(iter(ds.data_vars.values())),name,run,step)
            finally:
                ds.close()
        result[step]=row
        print("GFS verified",step,flush=True)
    return result


def graphcast_url(run):
    return f"{BASE}/{CODE}/{run:%Y/%m%d}/{CODE}_{run:%Y%m%d%H}_f000_f240_06.nc"


def graphcast_fields(run,fs):
    result={}
    with fs.open(graphcast_url(run),"rb",block_size=1024*1024,cache_type="readahead") as handle:
        with xr.open_dataset(handle,engine="h5netcdf",decode_times=True) as ds:
            lat,lon,time=pick(ds,("latitude","lat")),pick(ds,("longitude","lon")),pick(ds,("time","valid_time","forecast_time"))
            times=np.asarray(ds[time].values)
            expected=stamp(run)+np.arange(0,241,6).astype("timedelta64[h]")
            if not np.issubdtype(times.dtype,np.datetime64) or not np.array_equal(times.astype("datetime64[s]"),expected):
                raise ValueError("GraphCast cycle/validity mismatch")
            y=np.asarray(ds[lat].values)
            x=(np.asarray(ds[lon].values)+180)%360-180
            ix=np.flatnonzero((x>=LON[0]-.5)&(x<=LON[-1]+.5))
            iy=np.flatnonzero((y>=LAT[0]-.5)&(y<=LAT[-1]+.5))
            for step in STEPS[:10]:
                def get(names,lev=None):
                    return field(ds,names,lat,lon,time,step,iy,ix,lev)
                result[step]={
                    "msl":regrid(x[ix],y[iy],pressure(*get(("mslp","msl","prmsl","mean_sea_level_pressure","pressure_msl")))),
                    "gh":regrid(x[ix],y[iy],height(*get(("z500","geopotential_500","geopotential_500hPa","gh500","z","geopotential","geopotential_height","gh"),500))),
                    "t850":regrid(x[ix],y[iy],temperature(*get(("t850","temperature_850","temperature_850hPa","t","temperature","air_temperature","tmp"),850))),
                }
                print("GraphCast verified",step,flush=True)
    return result


def weights(step, active):
    # Same base anchors and synoptic agreement bonus as the 15-day tendency.
    # Intermediate steps use linear weights, NOT interpolated meteorological fields.
    knots=[3,7,10,15]
    base={k:float(np.interp(step/24,knots,v)) for k,v in zip(BASE_MODELS,
        ([.50,.40,.40,.20],[.30,.40,.20,.30],[.20,.20,.30,.40]))}
    area=np.broadcast_to(np.cos(np.radians(LAT))[:,None],(len(LAT),len(LON)))
    def distance(a,b):
        return math.sqrt(sum(float(np.average(((active[a][k]-active[b][k])/SCALES[k])**2,weights=area)) for k in FIELDS)/3)
    bonus=max(0.,1.-sum(base.values()))
    winner=None
    if bonus>1e-8:
        winner=min(BASE_MODELS,key=lambda a:(sum(base[b]*distance(a,b) for b in BASE_MODELS),-base[a]))
        base[winner]+=bonus
    # Provisional 20% GraphCast share, tapered before its verified +240h limit.
    gc=.20 if step<=192 else .15 if step==216 else .10 if step==240 else 0.
    expected=set(BASE_MODELS)|({"graphcast"} if gc else set())
    if set(active)!=expected:
        raise ValueError("Required model missing")
    result={k:v*(1.-gc) for k,v in base.items()}
    if gc:result["graphcast"]=gc
    if abs(sum(result.values())-1.)>1e-8:
        raise ValueError("Weight normalization failed")
    spread=max(distance(a,b) for a in active for b in active)
    return result,winner,spread


def render_temperature(values,run,step,source):
    from matplotlib.patches import Rectangle, FancyBboxPatch
    fig=plt.figure(figsize=(14,9),dpi=155,facecolor=NAVY)
    ax=fig.add_axes([.012,.075,.858,.81],projection=ccrs.PlateCarree())
    tr=ccrs.PlateCarree()
    ax.set_extent(EXTENT,crs=tr)
    shade=ax.contourf(LON,LAT,values,levels=KFS_T850_LEVELS,cmap=KFS_T850_CMAP,norm=KFS_T850_NORM,extend="both",transform=tr)
    ax.coastlines("110m",linewidth=.65,color="#14242c")
    ax.add_feature(cf.BORDERS,linewidth=.43,edgecolor="#14242c")
    lines=ax.contour(LON,LAT,values,levels=np.arange(-40,41,5),colors="#18212a",linewidths=.6,transform=tr)
    ax.clabel(lines,fmt="%d",fontsize=8)
    cax=fig.add_axes([.896,.105,.023,.738])
    cb=fig.colorbar(shade,cax=cax,orientation="vertical",ticks=np.arange(-40,41,10))
    cb.ax.tick_params(colors=WHITE,labelsize=9)
    fig.text(.886,.869,"T850 (°C)",color=WHITE,fontsize=11,fontweight="bold")
    fig.add_artist(Rectangle((.016,.944),.004,.034,transform=fig.transFigure,facecolor="#23c9fa",edgecolor="none"))
    fig.text(.028,.949,"KFS MÉTÉO",fontsize=22,color=WHITE,fontweight="bold")
    fig.text(.275,.958,"Température à 850 hPa",fontsize=17,color=WHITE,fontweight="bold")
    fig.text(.275,.932,"Température en altitude (°C)",fontsize=10,color="#bdd5e8")
    fig.text(.653,.958,"KFS Consensus",fontsize=12,color=WHITE,fontweight="bold")
    fig.text(.653,.932,f"Run {run:%d/%m/%Y · %HZ}",fontsize=10,color="#bdd5e8")
    fig.add_artist(FancyBboxPatch((.866,.919),.119,.064,boxstyle="round,pad=.004,rounding_size=.008",transform=fig.transFigure,facecolor="#14375a",edgecolor="#40c5ef",linewidth=1))
    fig.text(.925,.951,"ÉCHÉANCE",color="#c5e1f3",ha="center",fontsize=8,fontweight="bold")
    fig.text(.925,.927,f"+{step} h",color=WHITE,ha="center",fontsize=18,fontweight="bold")
    fig.text(.015,.898,f"VALIDITÉ  {run+timedelta(hours=step):%d/%m/%Y à %HZ}  ·  Atlantique Nord / Europe",fontsize=11,color=WHITE,fontweight="bold")
    fig.text(.016,.038,"KFS MÉTÉO  ·  CARTES MODÈLES",color=WHITE,fontsize=10,fontweight="bold")
    fig.text(.33,.038,f"Source : {source} | Consensus expérimental",color="#c5dbea",fontsize=9)
    fig.text(.984,.038,"UTC",color="#44c9f7",fontsize=10,fontweight="bold",ha="right")
    return fig


def sample(grids):
    samples=[]
    for lat,lon in SITES:
        i,j=int(np.argmin(abs(LAT-lat))),int(np.argmin(abs(LON-lon)))
        samples.append({"lat":float(LAT[i]),"lon":float(LON[j]),"fields":{
            m:{"pressure_msl":round(float(g["msl"][i,j]),4),
               "temperature_850hpa":round(float(g["t850"][i,j]),4),
               "geopotential_height_500hpa":round(float(g["gh"][i,j])*10,4)}
            for m,g in grids.items()}})
    return samples


def generate(run,fs):
    ROOT.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory() as td:
        tmp=Path(td)
        inputs={m:ecmwf_fields(m,run,tmp) for m in BASE_MODELS[:2]}
        inputs["gfs"]=gfs_fields(run)
        inputs["graphcast"]=graphcast_fields(run,fs)
        stage=tmp/"publish"
        stage.mkdir()
        maps,details,grids,archive={},{},{},{}
        for step in STEPS:
            active={m:by_step[step] for m,by_step in inputs.items() if step in by_step}
            w,bonus,spread=weights(step,active)
            blend={k:sum(w[m]*g[k] for m,g in active.items()).astype(np.float32) for k in FIELDS}
            if not all(np.isfinite(v).all() for v in blend.values()):
                raise ValueError("Invalid consensus")
            source="IFS / AIFS / GFS"+(" / GraphCast" if "graphcast" in active else "")
            names={}
            for kind,fig in (("z500_msl",render_z500(LON,LAT,blend["gh"],blend["msl"],"KFS Consensus",run,step,source)),
                             ("t850",render_temperature(blend["t850"],run,step,source))):
                name=f"kfs-h{step:03}-{kind}.png"
                try:fig.savefig(stage/name,facecolor=fig.get_facecolor())
                finally:plt.close(fig)
                names[kind]="forecast-maps/europe/"+name
            name=f"kfs-h{step:03}-grid.npz"
            np.savez_compressed(stage/name,lon=LON,lat=LAT,msl_hpa=blend["msl"],z500_dam=blend["gh"],t850_c=blend["t850"],
                                run_utc=run.isoformat(),valid_utc=(run+timedelta(hours=step)).isoformat())
            maps[str(step)]=names
            grids[str(step)]="forecast-maps/europe/"+name
            details[str(step)]={"valid_utc":(run+timedelta(hours=step)).isoformat(),"weights":w,"bonus_model":bonus,
                                "normalized_spread":round(spread,3),"runs_utc":{m:run.isoformat() for m in active}}
            archive[str(step)]=sample({**active,"kfs":blend})
            print("KFS verified",step,w,flush=True)
        assert len(maps)==15 and len(list(stage.glob("*.png")))==30
        manifest={"schema":1,"model":"kfs","label":"KFS Consensus (expérimental)","generated_utc":datetime.now(timezone.utc).isoformat(),
                  "run_utc":run.isoformat(),"step_hours":24,"steps":list(STEPS),"maps":{"kfs":maps},
                  "runs_utc":{"kfs":{str(s):run.isoformat() for s in STEPS}},"details":details,"grids":grids,
                  "source":"Native IFS, AIFS, GFS, GraphCast NOAA/CIRA (IFS initialization)","graphcast_source_url":graphcast_url(run),
                  "graphcast_max_hours":240,"style":STYLE_VERSION,"method":"Consensus pondéré expérimental; bonus synoptique de la tendance KFS; GraphCast 20% puis 15/10% avant J+10.",
                  "units":{"msl_hpa":"hPa","z500_dam":"dam","t850_c":"°C"}}
        # Only a complete cycle enters the repository. Git commit publishes all files together.
        for path in stage.iterdir():
            os.replace(path,ROOT/path.name) if path.stat().st_dev==ROOT.stat().st_dev else __import__("shutil").move(str(path),str(ROOT/path.name))
        aroot=Path("data/kfs-model-verification")
        aroot.mkdir(parents=True,exist_ok=True)
        (aroot/f"{run:%Y%m%d%H}.json").write_text(json.dumps({"schema":1,"run_utc":run.isoformat(),"details":details,"samples":archive},ensure_ascii=False,separators=(",",":"))+"\n")
        MANIFEST.write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+"\n")
    print("Complete KFS cycle",run,flush=True)


def self_test():
    shape=(len(LAT),len(LON))
    fake={"msl":np.full(shape,1010.),"gh":np.full(shape,550.),"t850":np.full(shape,5.)}
    for step in STEPS:
        active={m:fake for m in BASE_MODELS}
        if step<=240:active["graphcast"]=fake
        w,_,spread=weights(step,active)
        assert abs(sum(w.values())-1)<1e-8 and spread==0 and min(w.values())>=0
        assert ("graphcast" in w)==(step<=240)
    assert np.array_equal(regrid(LON,LAT,fake["msl"]),fake["msl"])
    try:weights(24,{m:fake for m in BASE_MODELS})
    except ValueError:pass
    else:raise AssertionError("Missing GraphCast accepted")
    print("KFS consensus tests passed")


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--self-test",action="store_true")
    args=parser.parse_args()
    if args.self_test:
        self_test()
        return
    now=datetime.now(timezone.utc)
    cycle=now.replace(hour=now.hour//12*12,minute=0,second=0,microsecond=0)
    old=json.loads(MANIFEST.read_text()) if MANIFEST.exists() else {}
    previous=utc(old["run_utc"]) if old.get("run_utc") else datetime(1970,1,1,tzinfo=timezone.utc)
    fs=fsspec.filesystem("https",client_kwargs={"trust_env":True})
    for run in (cycle,cycle-timedelta(hours=12)):
        if run<=previous:break
        try:
            if not fs.exists(graphcast_url(run)):
                print("Waiting for native GraphCast",run)
                continue
            if any(utc(ecmwf_latest(m,360))<run for m in BASE_MODELS[:2]):
                print("Waiting for ECMWF +360h",run)
                continue
            probe=Herbie(run.replace(tzinfo=None),model="gfs",product="pgrb2.0p25",fxx=360,verbose=False)
            if not probe.grib:
                print("Waiting for GFS +360h",run)
                continue
        except Exception as exc:
            print("Input availability probe:",run,exc,flush=True)
            continue
        generate(run,fs)
        return
    print("No newer complete candidate; previous KFS publication preserved",flush=True)


if __name__=="__main__":
    main()
