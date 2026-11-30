#!/usr/bin/env python3
"""KFS Europe: separate 850 hPa temperature and 500 hPa heights / sea-level pressure."""
import json
import os
import shutil
import signal
from datetime import datetime, timezone, timedelta
from pathlib import Path
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patheffects as pe
from matplotlib.colors import ListedColormap, BoundaryNorm
from kfs_premium_palettes import (
    KFS_Z500_CMAP, KFS_Z500_NORM, KFS_Z500_LEVELS, KFS_Z500_TICKS,
    KFS_T850_CMAP, KFS_T850_NORM, KFS_T850_LEVELS, KFS_T850_TICKS,
    KFS_T850_ISOTHERMS, KFS_T850_COLD_ISOTHERMS,
)
import numpy as np
import cartopy.crs as ccrs
import cartopy.feature as cf
import xarray as xr
from ecmwf.opendata import Client

# Hard deadline for optional phase retrieval, independent of HTTP retry delays.
class PhaseDeadline(BaseException):
    pass

def phase_timeout(signum, frame):
    raise PhaseDeadline("Budget de récupération sf dépassé (25 s)")

OUT = Path("forecast-maps/europe")
OUT.mkdir(parents=True, exist_ok=True)
STEPS = [24, 48, 72, 120, 168, 240, 360]
MODELS = {"ifs": "ECMWF IFS", "aifs-single": "ECMWF AIFS"}
EXTENT = [-65, 40, 30, 85]  # Atlantique Nord, Groenland et Europe
OLD_PATH=OUT/"metadata.json"
try:
    previous=json.loads(OLD_PATH.read_text(encoding="utf-8"))
except (FileNotFoundError,ValueError):
    previous={}
result={"generated_utc":datetime.now(timezone.utc).isoformat(),
        "source":"ECMWF Open Data (CC BY 4.0)",
        "maps":previous.get("maps",{}),"runs_utc":previous.get("runs_utc",{}),
        "errors":{},"unavailable_fields":previous.get("unavailable_fields",{})}
STAGING=OUT/"_kfs_europe_ecmwf_tmp"
STAGING.mkdir(parents=True,exist_ok=True)
NEW={}
UPDATED=0
def when(value):
    try:
        d=datetime.fromisoformat(str(value).replace("Z","+00:00"))
        return d.replace(tzinfo=timezone.utc) if d.tzinfo is None else d.astimezone(timezone.utc)
    except (ValueError,TypeError):
        return datetime(1970,1,1,tzinfo=timezone.utc)
def run_label(value):
    return "RUN "+when(value).strftime("%HZ du %d/%m/%Y")


def read(path, name):
    ds = xr.open_dataset(path, engine="cfgrib", backend_kwargs={"indexpath": ""})
    try:
        a = ds[name].squeeze().load()
        lat = np.asarray(a.latitude.values)
        lon = ((np.asarray(a.longitude.values)+180)%360)-180
        iy = np.where((lat>=28)&(lat<=87))[0]
        ix = np.where((lon>=-67)&(lon<=42))[0]
        ix = ix[np.argsort(lon[ix])]
        return lon[ix], lat[iy], a.values[np.ix_(iy,ix)], str(a.attrs.get("units", "")), np.datetime_as_string(np.asarray(a.time.values),unit="m")+"Z"
    finally:
        ds.close()

def canvas():
    fig = plt.figure(figsize=(14,9), dpi=155)
    ax = fig.add_subplot(111, projection=ccrs.PlateCarree())
    ax.set_extent(EXTENT, crs=ccrs.PlateCarree())
    ax.add_feature(cf.LAND, facecolor="#f0f0f0")
    ax.add_feature(cf.OCEAN, facecolor="#dceaf3")
    ax.coastlines("110m", linewidth=.7)
    ax.add_feature(cf.BORDERS, linewidth=.4)
    return fig, ax

def save_map(fig, model, step, field):
    filename=f"{model}-h{step:03}-{field}.png"
    fig.savefig(STAGING/filename, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    NEW[field] = "forecast-maps/europe/"+filename


# Palette contraste : pas de couleur sur les cellules seches (<0.1 mm).
# Seuils communs rain/snow ; couleurs specifiques a chaque hydrometeore.
PRECIP_LEVELS = [0.1,0.25,0.5,1,2,3,5,8,12,20,30,45,65,90]
RAIN_COLORS = ["#91e0ff","#55c5ff","#1b95ed","#1164cb","#143ba6","#167e91",
               "#23b85a","#85d232","#e0df23","#f6b12e","#ef772a","#da3740",
               "#a72564","#6e155b"]
SNOW_COLORS = ["#a7f0ff","#6fdcff","#3db7fb","#1e81ed","#2659cc","#5338bd",
               "#7744cd","#9950e1","#b44ede","#c73bb5","#d21a84","#a60c77",
               "#7b0c71","#500557"]

def render_precip(x,y,data,model,title,step,run_utc,kind,filename):
    cmap=ListedColormap(RAIN_COLORS if kind in ("rain","total") else SNOW_COLORS)
    norm=BoundaryNorm(PRECIP_LEVELS,cmap.N,extend="max")
    fig,ax=canvas()
    display=np.ma.masked_where(~np.isfinite(data)|(data<0.1),data)
    shade=ax.pcolormesh(x,y,display,cmap=cmap,norm=norm,shading="auto",
                        transform=ccrs.PlateCarree(),rasterized=True)
    labels={"rain":"Pluie (neige déduite du cumul total)",
            "snow":"Neige (équivalent-eau, PAS une épaisseur au sol)",
            "total":"Pluie + neige (cumul total)"}
    fig.colorbar(shade,ax=ax,orientation="horizontal",pad=.04,shrink=.8,
                 extend="max",ticks=[.1,.5,1,2,5,12,30,65],
                 label=labels[kind]+" — mm / 6 h")
    if kind=="snow":
        note="La carte indique les mm d'équivalent-eau, pas des cm de neige."
    elif kind=="rain":
        note="Cumul liquide estimé = précipitations totales - équivalent-eau neige."
    else:
        note="Cumul total, incluant pluie et neige."
    ax.set_title(f"KFS MÉTÉO | {title} | Atlantique Nord · Groenland · Europe | +{step} h\n"
                 f"{labels[kind]} | période +{step-6} à +{step} h\n"
                 f"{run_label(run_utc)} UTC · {note}")
    save_map(fig,model,step,filename)

for model, title in MODELS.items():
    client=Client(source="ecmwf",model=model,resol="0p25",maximum_retries=2,retry_after=5)
    result["maps"].setdefault(model,{})
    result["runs_utc"].setdefault(model,{})
    for step in STEPS:
        # IFS Open Data: 00Z/12Z now extend to +360 h; latest() selects an available cycle.
        key=f"{model}-h{step:03}"
        try:
            latest=client.latest(stream="oper",type="fc",step=step,param="2t")
            cycle=when(latest)
        except Exception as exc:
            result["errors"][key+"-availability"]=str(exc)[:160]
            continue
        old_cycle=when(result["runs_utc"][model].get(str(step)))
        missing_phase=bool(result["unavailable_fields"].get(model,{}).get(str(step)))
        retry_phase=os.getenv("KFS_RETRY_MISSING_PHASE","0")=="1"
        if cycle<old_cycle or (cycle==old_cycle and not (missing_phase and retry_phase)):
            continue
        NEW={}
        print("EUROPE ECMWF NEW CYCLE",model,step,run_label(cycle),flush=True)
        def retrieve(**kwargs):
            # Never mix different 00Z/06Z/12Z/18Z source cycles in the same map.
            return client.retrieve(date=cycle.strftime("%Y-%m-%d"),time=cycle.hour,**kwargs)

        temp_path=OUT/(key+"-t850.grib2")
        pres_path=OUT/(key+"-msl.grib2")
        height_path=OUT/(key+"-gh500.grib2")
        try:
            # Temperature at 850 hPa alone, no MSLP overlay.
            retrieve(stream="oper",type="fc",step=step,param="t",levelist=850,target=str(temp_path))
            x,y,temp,units,run_utc=read(temp_path,"t")
            
            if np.nanmedian(temp)<150: raise ValueError("Unexpected 850 hPa temperature units: "+units)
            fig,ax=canvas()
            shade=ax.contourf(x,y,temp-273.15,levels=KFS_T850_LEVELS,
                cmap=KFS_T850_CMAP,norm=KFS_T850_NORM,
                              extend="both",transform=ccrs.PlateCarree())
            # Isothermes noires fines de 4 en 4 degres, contours derives
            # exclusivement du meme champ GRIB que les couleurs.
            isotherms=ax.contour(
                x,y,temp-273.15,
                levels=KFS_T850_ISOTHERMS,colors="#17202A",
                linewidths=[1.15 if t in KFS_T850_COLD_ISOTHERMS else 0.48
                            for t in KFS_T850_ISOTHERMS],
                alpha=0.90,transform=ccrs.PlateCarree())
            # Priorite aux etiquettes -10 C et -5 C, plus grosses et contrastees.
            iso_labels=ax.clabel(
                isotherms,levels=KFS_T850_COLD_ISOTHERMS,
                inline=True,inline_spacing=3,
                fmt="%d",fontsize=9,colors="#16212A")
            # Les autres isothermes sont plus discrètes.
            other_levels=tuple(
                t for t in KFS_T850_ISOTHERMS
                if t not in KFS_T850_COLD_ISOTHERMS)
            iso_labels+=ax.clabel(
                isotherms,levels=other_levels,
                inline=True,inline_spacing=4,
                fmt="%d",fontsize=7,colors="#16212A")
            for label in iso_labels:
                label.set_path_effects([
                    pe.Stroke(linewidth=1.5,foreground="#EAF3EC"),
                    pe.Normal(),
                ])
            fig.colorbar(shade,ax=ax,orientation="horizontal",pad=.04,shrink=.8,ticks=KFS_T850_TICKS,
                         label="Température à 850 hPa (°C) · Couleurs KFS météo")
            ax.set_title(f"KFS MÉTÉO | {title} | Atlantique Nord · Groenland · Europe | +{step} h\nTempérature 850 hPa · {run_label(run_utc)} UTC · Validité : {(datetime.fromisoformat(run_utc.replace('Z','+00:00'))+timedelta(hours=step)).strftime('%d/%m %H:%M')} UTC")
            save_map(fig,model,step,"t850")
        except Exception as exc:
            result["errors"][key+"-t850"]=str(exc)[:350]
        try:
            # Real 500 hPa geopotential height (not 500 hPa temperature).
            retrieve(stream="oper",type="fc",step=step,param="msl",target=str(pres_path))
            retrieve(stream="oper",type="fc",step=step,param="gh",levelist=500,target=str(height_path))
            x,y,msl,_,run_utc=read(pres_path,"msl")
            
            x2,y2,gh,units,_=read(height_path,"gh")
            if not (np.array_equal(x,x2) and np.array_equal(y,y2)):
                raise ValueError("500 hPa and MSLP grids differ")
            # ECMWF 'gh' is geopotential height, in metres (convert to decametres).
            if not 4000 < np.nanmedian(gh) < 6500:
                raise ValueError("Unexpected geopotential height values/units: "+units)
            if not 90000 < np.nanmedian(msl) < 110000:
                raise ValueError("Unexpected MSL pressure values")
            fig,ax=canvas()
            shade=ax.contourf(x,y,gh/10,levels=KFS_Z500_LEVELS,
                cmap=KFS_Z500_CMAP,norm=KFS_Z500_NORM,
                              extend="both",transform=ccrs.PlateCarree())
            # Z500 est colore, les lignes blanches representent UNIQUEMENT la MSLP.
            # Les isohypses sombres sont supprimees pour ne pas masquer les isobares.
            lines=ax.contour(
                x,y,msl/100,levels=np.arange(940,1061,5),
                colors="#FFFFFF",linewidths=1.25,linestyles="solid",
                transform=ccrs.PlateCarree())
            labels=ax.clabel(lines,inline=True,inline_spacing=4,
                             fmt="%d",fontsize=7.5,colors="#FFFFFF")
            for label in labels:
                label.set_path_effects([
                    pe.Stroke(linewidth=2.0,foreground="#122337"),
                    pe.Normal(),
                ])
            fig.colorbar(shade,ax=ax,orientation="horizontal",pad=.04,shrink=.8,ticks=KFS_Z500_TICKS,
                         label="Géopotentiel Z500 (dam) · Couleurs KFS météo")
            ax.set_title(f"KFS MÉTÉO | {title} | Atlantique Nord · Groenland · Europe | +{step} h\nZ500 (dam) et pression au sol (hPa) · {run_label(run_utc)} UTC · Validité : {(datetime.fromisoformat(run_utc.replace('Z','+00:00'))+timedelta(hours=step)).strftime('%d/%m %H:%M')} UTC")
            save_map(fig,model,step,"z500_msl")
        except Exception as exc:
            result["errors"][key+"-z500_msl"]=str(exc)[:350]
        finally:
            for p in (temp_path,pres_path,height_path):
                p.unlink(missing_ok=True)

        # Vent moyen à 10 m : norme des composantes U/V, convertie de m/s en km/h.
        wind_path=OUT/(key+"-wind10m.grib2")
        try:
            retrieve(stream="oper",type="fc",step=step,param=["10u","10v"],target=str(wind_path))
            x,y,u,uu,run_u=read(wind_path,"u10")
            x2,y2,v,uv,run_v=read(wind_path,"v10")
            if not (np.array_equal(x,x2) and np.array_equal(y,y2) and run_u==run_v):
                raise ValueError("Incoherence des champs de vent U/V")
            if np.nanmax(np.abs(u))>180 or np.nanmax(np.abs(v))>180:
                raise ValueError("Vent 10 m hors limites physiques")
            kmh=np.hypot(u,v)*3.6
            fig,ax=canvas()
            shade=ax.contourf(x,y,kmh,levels=[0,10,20,30,40,50,60,75,90,110,130,160,200],
                              cmap="turbo",extend="max",transform=ccrs.PlateCarree())
            xx,yy=np.meshgrid(x,y)
            skip=(slice(None,None,max(1,len(y)//22)),slice(None,None,max(1,len(x)//26)))
            ax.quiver(xx[skip],yy[skip],u[skip],v[skip],color="#233245",alpha=.78,
                      scale=680,width=.0016,transform=ccrs.PlateCarree())
            fig.colorbar(shade,ax=ax,orientation="horizontal",pad=.04,shrink=.8,
                         label="Vitesse du vent à 10 m (km/h) — flèches : direction")
            ax.set_title(f"KFS MÉTÉO | {title} | Atlantique Nord · Groenland · Europe | +{step} h\nVent 10 m · {run_label(run_u)} UTC · Validité : {(datetime.fromisoformat(run_u.replace('Z','+00:00'))+timedelta(hours=step)).strftime('%d/%m %H:%M')} UTC")
            save_map(fig,model,step,"wind10m")
        except Exception as exc:
            result["errors"][key+"-wind10m"]=str(exc)[:350]
        finally:
            wind_path.unlink(missing_ok=True)

        # Le cumul total est indépendant du champ de neige sf.
        # Ne jamais substituer sd (stock de neige) à sf (chutes de neige).
        wet_now=OUT/(key+"-wet6h-now.grib2")
        wet_prev=OUT/(key+"-wet6h-prev.grib2")
        snow_now=OUT/(key+"-snow6h-now.grib2")
        snow_prev=OUT/(key+"-snow6h-prev.grib2")
        def to_mm(units):
            u=units.lower().replace(" ","").replace("**","^").replace("−","-")
            if u in ("m","metre","meter","mofwaterequivalent","mofwaterequivalent(s)"): return 1000.0
            if u in ("kgm^-2","kg/m^2","kgm-2","mm","kgm^(-2)"): return 1.0
            raise ValueError("Unité GRIB non reconnue : "+repr(units))
        def checked_pair(current,prior,var):
            xx,yy,v,u,t=read(current,var)
            xp,yp,p,up,pt=read(prior,var)
            if not (np.array_equal(xx,xp) and np.array_equal(yy,yp)
                    and when(t)==when(pt)==cycle):
                raise ValueError("Runs / grilles incohérents pour "+var)
            delta=np.maximum(0,v*to_mm(u)-p*to_mm(up))
            if not np.isfinite(delta).all():raise ValueError("Cumul non fini "+var)
            return xx,yy,delta,u,t
        try:
            retrieve(stream="oper",type="fc",step=step,param="tp",target=str(wet_now))
            retrieve(stream="oper",type="fc",step=step-6,param="tp",target=str(wet_prev))
            x,y,total,tp_units,run_now=checked_pair(wet_now,wet_prev,"tp")
            render_precip(x,y,total,model,title,step,run_now,"total","precip6h")
            snow_errors=[]
            # Optional phase: one source only, bounded by a hard deadline.
            # The next model cycle retries naturally; manual runs can recover the same cycle.
            previous_handler=signal.signal(signal.SIGALRM,phase_timeout)
            try:
                signal.alarm(25)
                for h,target in ((step,snow_now),(step-6,snow_prev)):
                    target.unlink(missing_ok=True)
                    retrieve(stream="oper",type="fc",step=h,param="sf",target=str(target))
                sx,sy,snow,sf_units,srun=checked_pair(snow_now,snow_prev,"sf")
                if not (np.array_equal(x,sx) and np.array_equal(y,sy)):
                    raise ValueError("Grilles tp/sf différentes")
            except (Exception,PhaseDeadline) as exc:
                snow_errors.append(str(exc)[:150])
            finally:
                signal.alarm(0)
                signal.signal(signal.SIGALRM,previous_handler)
            if not snow_errors:
                try:
                    neige=np.minimum(total,snow)
                    pluie=np.maximum(0,total-neige)
                    render_precip(x,y,pluie,model,title,step,run_now,"rain","rain6h")
                    render_precip(x,y,neige,model,title,step,run_now,"snow","snow6h")
                    result.setdefault("precip_units",{}).setdefault(model,{})[str(step)]={"tp":tp_units,"sf":sf_units}
                except Exception as exc:
                    snow_errors.append(str(exc)[:150])
            if not {"rain6h","snow6h"}.issubset(NEW):
                for f in ("rain6h","snow6h"):
                    if f in NEW:
                        (STAGING/Path(NEW.pop(f)).name).unlink(missing_ok=True)
                result["errors"][key+"-phase"]="; ".join(snow_errors)[:350]
                print("EUROPE ECMWF PHASE UNAVAILABLE",model,step,result["errors"][key+"-phase"],flush=True)
        except Exception as exc:
            result["errors"][key+"-precip6h"]=str(exc)[:350]
            print("EUROPE ECMWF PRECIP ERROR",model,step,str(exc)[:350],flush=True)
        finally:
            for file in (wet_now,wet_prev,snow_now,snow_prev):
                file.unlink(missing_ok=True)
        essential={"t850","z500_msl","wind10m","precip6h"}
        if essential.issubset(NEW):
            for filename in NEW.values():
                os.replace(STAGING/Path(filename).name,OUT/Path(filename).name)
            result["maps"][model][str(step)]=dict(NEW)
            result["runs_utc"][model][str(step)]=cycle.isoformat()
            missing=sorted({"rain6h","snow6h"}-set(NEW))
            result["unavailable_fields"].setdefault(model,{})[str(step)]=missing
            # Supprimer les anciennes cartes de phase, pour éviter de les présenter sous le nouveau run.
            for field in missing:
                (OUT/f"{model}-h{step:03}-{field}.png").unlink(missing_ok=True)
            UPDATED+=1
            print("EUROPE ECMWF PUBLISHED",model,step,run_label(cycle),flush=True)
        else:
            print("EUROPE ECMWF WAITING",model,step,"missing",sorted(essential-set(NEW)),flush=True)
            for file in NEW.values():
                (STAGING/Path(file).name).unlink(missing_ok=True)
shutil.rmtree(STAGING,ignore_errors=True)
if not UPDATED:
    print("ECMWF Europe: aucun nouveau pas complet ; cartes précédentes conservées.")
    raise SystemExit(0)
(OUT/"metadata.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
print("ECMWF summary",json.dumps({"maps":result["maps"],"errors":result["errors"]},ensure_ascii=False),flush=True)
if not result["maps"]: raise RuntimeError("No real ECMWF fields; publication aborted")
