#!/usr/bin/env python3
"""Independent GraphCast Operational (NOAA/CIRA, IFS initialisation) Europe atlas.
Source: https://registry.opendata.aws/aiwp/ ; Radford et al. (2025), doi:10.1175/BAMS-D-24-0057.1.
Only native fields and exact 6-hour valid times; no AIGFS fallback.
"""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import os
import numpy as np
import xarray as xr
import fsspec
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import cartopy.crs as ccrs
import cartopy.feature as cf
from kfs_premium_palettes import KFS_T850_CMAP,KFS_T850_NORM,KFS_T850_LEVELS,KFS_T850_TICKS,KFS_Z500_CMAP,KFS_Z500_NORM,KFS_Z500_LEVELS,KFS_Z500_TICKS

from kfs_atlas_z500 import render_z500, STYLE_VERSION, style_atlas_frame

ROOT=Path("forecast-maps/europe")
MANIFEST=ROOT/"graphcast-metadata.json"
CODE="GRAP_v100_IFS"
BASE="https://noaa-oar-mlwp-data.s3.amazonaws.com"
STEPS=(24,48,72,120,168,240)
FIELDS=("t850","z500_msl","wind10m","precip6h")
NOW=datetime.now(timezone.utc)

def pick(ds,names):
    for n in names:
        if n in ds: return n
    raise ValueError(f"Missing {names}; available {list(ds.variables)}")

def field(ds, names, lat, lon, time, step, iy, ix, level=None):
    a=ds[pick(ds,names)]
    if level is not None:
        dims=[d for d in a.dims if d not in (lat,lon,time)]
        if dims:
            if len(dims)!=1: raise ValueError(f"Ambiguous pressure axis {a.dims}")
            d=dims[0]
            vals=np.asarray(a[d].values,dtype=float)
            hits=np.flatnonzero((vals==level)|(vals==level*100))
            if len(hits)!=1: raise ValueError(f"Missing {level} hPa in {vals}")
            a=a.isel({d:int(hits[0])})
    a=a.isel({time:step//6,lat:iy,lon:ix}).transpose(lat,lon)
    v=np.asarray(a.values,dtype=float)
    if not np.isfinite(v).all(): raise ValueError("Nonfinite data")
    u=str(a.attrs.get("units","")).lower().replace(" ","").replace("**","").replace("^","").replace("°","").replace("²","2").replace("−","-").replace("⁻","-")
    return v,u

def temperature(v,u):
    if u in ("k","kelvin","degk"): v=v-273.15
    elif u not in ("c","degc","celsius","degree_celsius","degrees_celsius"): raise ValueError("Temperature unit "+u)
    if not -100<np.median(v)<60: raise ValueError("Temperature range")
    return v

def pressure(v,u):
    if u in ("pa","pascal","pascals"): v=v/100
    elif u not in ("hpa","mb","mbar","millibar"): raise ValueError("Pressure unit "+u)
    if not 900<np.median(v)<1100: raise ValueError("Pressure range")
    return v

def height(v,u):
    if u in ("m2s-2","m2/s2","m2s-2.0","j/kg"): v=v/9.80665
    elif u not in ("m","gpm","meter","meters","metre","metres"): raise ValueError("Geopotential unit "+u)
    if not 4000<np.median(v)<6500: raise ValueError("Height range")
    return v/10

def wind(v,u):
    if u not in ("ms-1","m/s","ms-1.0","meter/second","meters/second"): raise ValueError("Wind unit "+u)
    if np.max(np.abs(v))>180: raise ValueError("Wind range")
    return v

def precip(v,u):
    if u in ("m","meter","metre"): v=v*1000
    elif u not in ("mm","kgm-2","kg/m2","kgm-2.0"): raise ValueError("Precipitation unit "+u)
    if np.min(v)<-0.1 or np.max(v)>1500: raise ValueError("Precipitation range")
    return np.maximum(v,0)

def draw(kind,values,lon,lat,run,step,path):
    if kind=="z500_msl":
        fig=render_z500(lon,lat,values[0],values[1],"GraphCast (IFS init.)",run,step,"NOAA/CIRA")
        try: fig.savefig(path,facecolor=fig.get_facecolor())
        finally: plt.close(fig)
        return
    fig=plt.figure(figsize=(14,9),dpi=140)
    try:
        ax=fig.add_subplot(111,projection=ccrs.PlateCarree())
        ax.set_extent([-65,40,30,85],crs=ccrs.PlateCarree())
        ax.add_feature(cf.LAND,facecolor="#f0f0f0")
        ax.add_feature(cf.OCEAN,facecolor="#dceaf3")
        ax.coastlines("110m",linewidth=.7)
        ax.add_feature(cf.BORDERS,linewidth=.4)
        args={"transform":ccrs.PlateCarree(),"extend":"both"}
        if kind=="t850":
            v=values[0]
            shade=ax.contourf(lon,lat,v,levels=KFS_T850_LEVELS,cmap=KFS_T850_CMAP,norm=KFS_T850_NORM,**args)
            lines=ax.contour(lon,lat,v,levels=np.arange(-40,41,5),colors="#18212a",linewidths=.5,transform=ccrs.PlateCarree())
            ax.clabel(lines,fontsize=7)
            label="Température 850 hPa (°C)"
        elif kind=="z500_msl":
            z,p=values
            shade=ax.contourf(lon,lat,z,levels=KFS_Z500_LEVELS,cmap=KFS_Z500_CMAP,norm=KFS_Z500_NORM,**args)
            lines=ax.contour(lon,lat,p,levels=np.arange(940,1061,5),colors="white",linewidths=1.2,transform=ccrs.PlateCarree())
            ax.clabel(lines,fontsize=8)
            label="Z500 (dam) et pression au sol (hPa)"
        elif kind=="wind10m":
            u,v=values
            shade=ax.contourf(lon,lat,np.hypot(u,v)*3.6,levels=[0,10,20,30,40,50,60,75,90,110,130,160,200],cmap="turbo",**args)
            xx,yy=np.meshgrid(lon,lat)
            sl=(slice(None,None,12),slice(None,None,16))
            ax.quiver(xx[sl],yy[sl],u[sl],v[sl],color="#233245",scale=680,width=.0016,transform=ccrs.PlateCarree())
            label="Vent moyen 10 m (km/h)"
        else:
            shade=ax.contourf(lon,lat,np.ma.masked_less(values[0],.1),levels=[.1,.25,.5,1,2,3,5,8,12,20,30,45,65,90],cmap="turbo",extend="max",transform=ccrs.PlateCarree())
            label="Précipitations totales sur 6 h (mm équivalent-eau)"
        fig.colorbar(shade,ax=ax,orientation="horizontal",pad=.04,shrink=.8,label=label)
        ax.set_title(f"KFS MÉTÉO | GraphCast (IFS init.) | +{step} h | {label}\nRun {run:%d/%m/%Y %HZ} · Validité {(run+timedelta(hours=step)):%d/%m %HZ} · NOAA/CIRA")
        style_atlas_frame(fig)
        fig.savefig(path,bbox_inches="tight",facecolor=fig.get_facecolor())
    finally: plt.close(fig)

def generate(ds,run,stage):
    lat=pick(ds,("latitude","lat"))
    lon=pick(ds,("longitude","lon"))
    time=pick(ds,("time","valid_time","forecast_time"))
    times=ds[time].values
    expected=np.datetime64(run.replace(tzinfo=None),"m")+np.arange(0,241,6).astype("timedelta64[h]")
    if not np.issubdtype(times.dtype,np.datetime64) or not np.array_equal(times.astype("datetime64[m]"),expected):
        raise ValueError("Native forecast times do not match advertised run")
    ys=np.asarray(ds[lat].values)
    xs=(np.asarray(ds[lon].values)+180)%360-180
    if ys.ndim!=1 or xs.ndim!=1: raise ValueError("Unsupported grid")
    iy=np.flatnonzero((ys>=28)&(ys<=87));ix=np.flatnonzero((xs>=-67)&(xs<=42));ix=ix[np.argsort(xs[ix])]
    if len(iy)<200 or len(ix)<400: raise ValueError("Incomplete Europe grid")
    maps={};errors={}
    print("GraphCast native schema",[(n,a.dims,a.attrs.get("units")) for n,a in ds.data_vars.items()],flush=True)
    for step in STEPS:
        def get(names,lev=None):return field(ds,names,lat,lon,time,step,iy,ix,lev)
        loaders={
            "t850":lambda:[temperature(*get(("t850","temperature_850","temperature_850hPa","t","temperature","air_temperature","tmp"),850))],
            "z500_msl":lambda:[height(*get(("z500","geopotential_500","geopotential_500hPa","gh500","z","geopotential","geopotential_height","gh"),500)),pressure(*get(("mslp","msl","prmsl","mean_sea_level_pressure","pressure_msl")))],
            "wind10m":lambda:[wind(*get(("u10","10u","u10m","10m_u_component_of_wind","u_wind_10m"))),wind(*get(("v10","10v","v10m","10m_v_component_of_wind","v_wind_10m")))],
            "precip6h":lambda:[precip(*get(("tp6h","tp","tp6","total_precipitation_6hr","total_precipitation_6h","precipitation_6hr","precip","apcp","total_precipitation")))]
        }
        for kind,loader in loaders.items():
            try:
                filename=f"graphcast-h{step:03}-{kind}.png"
                draw(kind,loader(),xs[ix],ys[iy],run,step,stage/filename)
                maps.setdefault(str(step),{})[kind]="forecast-maps/europe/"+filename
            except Exception as e:
                errors[f"{step}-{kind}"]=str(e)[:400]
                print("GraphCast field unavailable",step,kind,e,flush=True)
    return maps,errors

def main():
    ROOT.mkdir(parents=True,exist_ok=True)
    old=json.loads(MANIFEST.read_text()) if MANIFEST.exists() else {}
    previous=datetime.fromisoformat(old["run_utc"]) if old.get("run_utc") else datetime(1970,1,1,tzinfo=timezone.utc)
    cycle=NOW.replace(hour=(NOW.hour//12)*12,minute=0,second=0,microsecond=0)
    fs=fsspec.filesystem("https",client_kwargs={"trust_env":True})
    for i in range(4):
        run=cycle-timedelta(hours=12*i)
        if run<previous or NOW-run>timedelta(hours=36):break
        if run==previous and all(len(old.get("maps",{}).get("graphcast",{}).get(str(s),{}))==len(FIELDS) and old.get("z500_style",{}).get(str(s))==STYLE_VERSION for s in STEPS):return
        url=f"{BASE}/{CODE}/{run:%Y/%m%d}/{CODE}_{run:%Y%m%d%H}_f000_f240_06.nc"
        try:
            if not fs.exists(url):continue
            with TemporaryDirectory(dir=ROOT) as temp:
                stage=Path(temp)
                with fs.open(url,"rb",block_size=1024*1024,cache_type="readahead") as handle:
                    with xr.open_dataset(handle,engine="h5netcdf",decode_times=True) as ds:
                        maps,errors=generate(ds,run,stage)
                if not maps:raise ValueError("No verified fields")
                style={s:STYLE_VERSION for s,r in maps.items() if "z500_msl" in r}
                if run==previous:
                    style={**old.get("z500_style",{}),**style}
                if run==previous:
                    prior=old.get("maps",{}).get("graphcast",{})
                    for s,record in prior.items():
                        maps.setdefault(s,{})
                        for kind,path in record.items():
                            if kind not in maps[s] and (ROOT/Path(path).name).is_file():maps[s][kind]=path
                for path in stage.glob("*.png"):os.replace(path,ROOT/path.name)
                manifest={"generated_utc":NOW.isoformat(),"run_utc":run.isoformat(),"source":"NOAA/CIRA GraphCast Operational (IFS initialization)","source_url":url,"citation":"Radford et al. 2025, doi:10.1175/BAMS-D-24-0057.1","maps":{"graphcast":maps},"runs_utc":{"graphcast":{s:run.isoformat() for s in maps}},"errors":errors,"z500_style":style}
                MANIFEST.write_text(json.dumps(manifest,indent=2,ensure_ascii=False)+"\n")
                print("GraphCast published",run,{s:list(v) for s,v in maps.items()},flush=True)
                return
        except Exception as e:print("GraphCast run rejected",run,e,flush=True)
    print("No newer verified GraphCast run; preserving existing maps",flush=True)

if __name__=="__main__":main()
