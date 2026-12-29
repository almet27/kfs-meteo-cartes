#!/usr/bin/env python3
"""KFS /france - cartes de risque indicatif ARÔME / ICON jusqu'à 48 h.

Échantillonnage géographique explicite (ne pas confondre avec la grille native).
Le potentiel d'orage ne constitue PAS une probabilité d'orage ou une vigilance.
La neige qui tombe n'est pas assimilée à une neige qui tient au sol : pour
ARÔME, seule une susceptibilité est estimée ; ICON utilise snow_depth natif.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
import json, math, time, shutil
from tempfile import TemporaryDirectory

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patheffects as pe
import numpy as np
import cartopy.crs as ccrs
import cartopy.feature as cfeature
from cartopy.io import shapereader
from shapely.geometry import Point
from shapely.prepared import prep
from check_france_risk_runs import run_info, get_run, META
from kfs_weather_cache import cached, validate_rows, record_quota, prune, utc_hour
from kfs_openmeteo_pacer import pace_openmeteo
from kfs_weather_symbols import overlay as draw_wmo_icons, representative as wmo_representative

OUT=Path("forecast-maps/france/risques")
OUT.mkdir(parents=True,exist_ok=True)
PERIODS=((0,6),(6,12),(12,24),(24,36),(36,48))
COMMON=("temperature_2m","wet_bulb_temperature_2m","cape","snowfall","rain",
  "precipitation","wind_speed_850hPa","wind_direction_850hPa",
  "wind_speed_500hPa","wind_direction_500hPa","wind_gusts_10m")
EXTRA={"arome":(),"icon_eu":("showers","snow_depth",
  "soil_temperature_0cm","snowfall_height")}
CODES={"arome":"meteofrance_arome_france","icon_eu":"icon_eu"}
LEVELS=("indisponible","sans_signal","faible","possible","marque")
COLORS={-1:"#8196aa",0:"#86d8bd",1:"#b9e39d",2:"#f8c666",3:"#df4058"}
LABELS={"orage":"Potentiel orageux","neige_sol":"Neige au sol / tenue possible"}

def isnum(x):
    return isinstance(x,(float,int)) and not isinstance(x,bool) and math.isfinite(x)

def wind_vector(speed,direction):
    if not isnum(speed) or not isnum(direction):return None
    rad=math.radians(direction)
    return -speed*math.sin(rad),-speed*math.cos(rad)

def shear_kmh(h,i):
    a=wind_vector(at(h,"wind_speed_850hPa",i),at(h,"wind_direction_850hPa",i))
    b=wind_vector(at(h,"wind_speed_500hPa",i),at(h,"wind_direction_500hPa",i))
    return math.hypot(b[0]-a[0],b[1]-a[1]) if a and b else None

def at(h,key,i):
    x=h.get(key,[])
    return x[i] if i<len(x) else None

def thunder_potential(h,i,model):
    cape=at(h,"cape",i)
    precip=at(h,"showers",i) if model=="icon_eu" else at(h,"precipitation",i)
    sh=shear_kmh(h,i)
    if not all(isnum(x) for x in (cape,precip,sh)):
        return -1
    # Indice qualitatif multi-critères : CAPE, cisaillement 850-500 hPa,
    # précipitations convectives ICON ou totales AROME (substitut imparfait).
    if cape>=1200 and sh>=45 and precip>=0.3:
        return 3
    if cape>=500 and sh>=25 and precip>=0.1:
        return 2
    if cape>=150 and (precip>=0.1 or sh>=40):
        return 1
    return 1 if cape>=500 else 0

def snow_ground_potential(h,i,model,previous_depth):
    snow=at(h,"snowfall",i)
    twb=at(h,"wet_bulb_temperature_2m",i)
    t2m=at(h,"temperature_2m",i)
    if not all(isnum(x) for x in (snow,twb,t2m)):
        return -1
    if model=="arome":
        # ARÔME ne fournit pas ici de neige AU SOL : ne pas la confirmer.
        if snow>=0.6 and twb<=0.0 and t2m<=1.0:return 2
        if snow>=0.2 and twb<=0.8 and t2m<=2.5:return 2
        return 1 if snow>0.05 and twb<=1.8 else 0
    depth=at(h,"snow_depth",i)
    soil=at(h,"soil_temperature_0cm",i)
    if not isnum(depth) or not isnum(soil):
        return -1
    increment=depth-previous_depth if isnum(previous_depth) else 0.0
    if (depth>=0.015 and soil<=1.5 and twb<=0.8 and
        increment>=0.005):
        return 3
    if depth>=0.005 and soil<=2.5 and twb<=1.5:
        return 2
    if snow>0.05 and twb<=1.8 and soil<=3.0:
        return 1
    return 0

def points():
    path=shapereader.natural_earth(resolution="110m",category="cultural",
                                  name="admin_0_countries")
    france=[]
    for item in shapereader.Reader(path).records():
        if item.attributes.get("ADMIN")=="France":
            france.append(item.geometry)
    if not france:raise RuntimeError("Polygone terrestre français introuvable")
    geom=prep(france[0])
    pts=[]
    # Espacement 25-35 km : ce N'EST PAS une sortie native à 2.5 km.
    for lat in np.arange(42.0,51.75,.32):
        for lon in np.arange(-5.45,9.75,.38):
            if geom.intersects(Point(float(lon),float(lat))):
                pts.append((round(float(lat),3),round(float(lon),3)))
    if len(pts)<150 or len(pts)>1200:
        raise RuntimeError("Maillage suspect : "+str(len(pts)))
    return pts

def get_batch(model,records,tries=3):
    lat=",".join(str(x[0]) for x in records)
    lon=",".join(str(x[1]) for x in records)
    names=COMMON+EXTRA[model]
    # weather_code est facultatif : ne jamais mettre en échec les cartes
    # existantes si un modèle ne fournit pas ce champ dérivé.
    include_weather=True
    err=None
    for attempt in range(tries+1):
        try:
            requested=names+(("weather_code",) if include_weather else ())
            url="https://api.open-meteo.com/v1/forecast?"+urlencode({
                "latitude":lat,"longitude":lon,"models":CODES[model],
                "hourly":",".join(requested),"forecast_hours":48,"timezone":"UTC"})
            pace_openmeteo(url)
            with urlopen(Request(url,headers={"User-Agent":"KFS-Meteo-OpenData/1.0"}),
                         timeout=45) as response:
                data=json.load(response)
            if isinstance(data,dict):data=[data]
            if len(data)!=len(records):raise ValueError("Nombre de localisations incorrect")
            for d in data:
                if not isinstance(d,dict) or not isinstance(d.get("hourly"),dict):
                    raise ValueError("Champs météo absents")
                h=d["hourly"]
                if len(h.get("time",[]))<42:raise ValueError("Prévision trop courte")
                for n in names:
                    if n not in h or sum(isnum(x) for x in h[n])<35:
                        raise ValueError("Champ incomplet "+n+" "+model)
            return data
        except (HTTPError,URLError,TimeoutError,ValueError) as exc:
            record_quota(exc)
            err=exc
            if isinstance(exc,HTTPError) and exc.code==400 and include_weather:
                include_weather=False
                print("KFS_WMO_MODEL_UNSUPPORTED",model,flush=True)
                continue
            if isinstance(exc,HTTPError) and exc.code in (400,401,403):
                raise
            if attempt<tries:time.sleep(2+3*min(attempt,2))
    raise RuntimeError("Source "+model+" temporairement indisponible: "+str(err)[:120])

def fetch_model(model,coords,source_run,window):
    chunk=18
    out=[]
    for i in range(0,len(coords),chunk):
        part=coords[i:i+chunk]
        ident={"model":CODES[model],"source_run":source_run,
               "window":window,"coords":part,"fields":COMMON+EXTRA[model]+("weather_code",),
               "hours":48}
        rows=cached("regional-hourly-v1",ident,lambda: get_batch(model,part),
                    lambda r: validate_rows(r,len(part),"hourly"))
        out.extend(rows)
    times=out[0]["hourly"]["time"]
    if any(r["hourly"]["time"]!=times for r in out):
        raise RuntimeError("Fenêtres horaires différentes : aucune publication")
    return out

def compute(model,data,period):
    left,right=period
    output={"orage":[],"neige_sol":[]}
    for d in data:
        h=d["hourly"]
        rows=min(len(h["time"]),48)
        a,b=max(0,left),min(rows,right)
        if b-a<4:
            raise RuntimeError("Période trop peu couverte : "+str(period))
        prev=at(h,"snow_depth",max(0,a-1))
        o=max(thunder_potential(h,i,model) for i in range(a,b))
        sn=max(snow_ground_potential(h,i,model,prev) for i in range(a,b))
        output["orage"].append(o)
        output["neige_sol"].append(sn)
    return output

def get_wmo_codes(data,indices):
    return [wmo_representative(
        [row.get("hourly",{}).get("weather_code",[])[i]
         for i in indices
         if i<len(row.get("hourly",{}).get("weather_code",[]))])
        for row in data]

def plot(model,variable,period,coords,values,issued,weather_codes=None):
    label=LABELS[variable]
    lo,hi=period
    fig=plt.figure(figsize=(11.4,10.2),dpi=120,facecolor="#092340")
    ax=fig.add_axes([.06,.14,.88,.70],projection=ccrs.PlateCarree())
    ax.set_extent([-5.8,9.8,41.2,51.8])
    ax.set_facecolor("#0c3054")
    ax.add_feature(cfeature.OCEAN,facecolor="#0d3558",zorder=0)
    ax.add_feature(cfeature.LAND,facecolor="#d9e5dd",zorder=0)
    ax.coastlines("110m",linewidth=.65,color="#283f4d")
    ax.add_feature(cfeature.BORDERS,linewidth=.7,edgecolor="#354d58")
    for grade in (-1,0,1,2,3):
        xs=[coords[i][1] for i,x in enumerate(values) if x==grade]
        ys=[coords[i][0] for i,x in enumerate(values) if x==grade]
        if xs:
            ax.scatter(xs,ys,c=COLORS[grade],s=64 if grade==3 else 34,
                       marker="o",edgecolors="#21384b",linewidths=.35,
                       transform=ccrs.PlateCarree(),zorder=4+grade)
    if weather_codes:
        try:
            added=draw_wmo_icons(ax,coords,weather_codes,max_icons=7)
            if added:print("KFS_WMO_ICONS_RISK",model,variable,period[1],added,flush=True)
        except Exception as exc:
            print("KFS_WMO_ICON_SKIPPED",str(exc)[:110],flush=True)
    fig.text(.05,.952,"KFS MÉTÉO  |  FRANCE COURT TERME",color="#edfaff",
             fontsize=16,weight="bold")
    fig.text(.05,.909,label+" • "+model.upper()+" • H+"+str(lo)+" à H+"+str(hi),
             color="#62d5f0",fontsize=15,weight="bold")
    fig.text(.05,.873,"Échantillon de "+str(len(coords))+" points sur le territoire",
             color="#bbdaee",fontsize=10)
    legend="   ".join(["● "+name for name in ("Donnée absente","Pas de signal","Faible","Possible","Marqué")])
    fig.text(.07,.091,legend,color="#f1f8ff",fontsize=11)
    fig.text(.06,.056,"Cartographie indicative, maillage ~25–35 km : cellules convectives plus fines possibles.",
             color="#c4d3e6",fontsize=9.7)
    footer=("ARÔME : tenue de neige estimée, non confirmée (pas de hauteur de neige au sol)."
            if model=="arome" and variable=="neige_sol"
            else "ICON : neige au sol modélisée, non constatée sur le terrain."
            if variable=="neige_sol" else
            "CAPE + cisaillement 850–500 hPa + précipitations ; pas de probabilité chiffrée.")
    fig.text(.06,.031,footer+" Aucune vigilance officielle.",
             color="#c4d3e6",fontsize=8.6)
    fname=f"risk-{model}-{variable}-h{hi:03d}.png"
    path=OUT/fname
    fig.savefig(path,dpi=120,facecolor=fig.get_facecolor())
    plt.close(fig)
    if path.stat().st_size<15000:raise RuntimeError("Image vide "+fname)
    return {"filename":fname,"url":"https://almet27.github.io/kfs-meteo-cartes/forecast-maps/france/risques/"+fname,
            "size_bytes":path.stat().st_size,
            "classes":{"indisponible":values.count(-1),"sans_signal":values.count(0),"faible":values.count(1),
                       "possible":values.count(2),"marque":values.count(3)},
            "start_h":lo,"end_h":hi}


# Bilans civils ARÔME / ICON à partir des mêmes échéances Open-Meteo
# que les cartes de risque. Ne jamais attribuer une prévision J+3 inexistante.
from zoneinfo import ZoneInfo
from matplotlib.colors import BoundaryNorm, ListedColormap
from matplotlib import colormaps

SHORT_OUT=Path("forecast-maps/france/shortterm-daily")
SHORT_OUT.mkdir(parents=True,exist_ok=True)
PARIS_ZONE=ZoneInfo("Europe/Paris")
SHORT_LABELS={"tmin":"Température minimale","tmax":"Température maximale",
              "gust":"Rafales maximales","precip":"Précipitations cumulées",
              "rain":"Pluie cumulée"}
SHORT_SOURCE={"tmin":"temperature_2m","tmax":"temperature_2m",
              "gust":"wind_gusts_10m","precip":"precipitation","rain":"rain"}
SHORT_CITIES=((-4.49,48.38,"Brest"),(-1.55,47.22,"Nantes"),(-.58,44.84,"Bordeaux"),
              (1.44,43.60,"Toulouse"),(2.35,48.86,"Paris"),(3.06,50.63,"Lille"),
              (1.10,49.44,"Rouen"),(4.84,45.76,"Lyon"),(5.37,43.30,"Marseille"),
              (7.75,48.58,"Strasbourg"),(7.26,43.71,"Nice"))

def short_utc(time_label):
    return datetime.fromisoformat(time_label.replace("Z","+00:00")).replace(tzinfo=timezone.utc)

def short_daily_values(data,indices,key,aggregation):
    values=[]
    for row in data:
        h=row.get("hourly",{})
        arr=h.get(key)
        if not isinstance(arr,list) or any(i>=len(arr) for i in indices):
            values.append(float("nan"))
            continue
        seq=[arr[i] for i in indices]
        if not seq or any(not isnum(v) for v in seq):
            values.append(float("nan"))
            continue
        values.append(float(min(seq) if aggregation=="min" else
                            max(seq) if aggregation=="max" else sum(seq)))
    return np.asarray(values,dtype=float)

def short_plot_daily(model,metric,day,coords,values,coverage,start,end,run,weather_codes=None):
    from matplotlib.colors import Normalize
    from kfs_surface_style import france_axes, surface as draw_surface, labels, symbols
    lons=np.unique(np.array([p[1] for p in coords],dtype=float))
    lats=np.unique(np.array([p[0] for p in coords],dtype=float))
    index_lon={round(float(v),3):i for i,v in enumerate(lons)}
    index_lat={round(float(v),3):i for i,v in enumerate(lats)}
    matrix=np.full((len(lats),len(lons)),np.nan)
    for (lat,lon),value in zip(coords,values):
        matrix[index_lat[round(lat,3)],index_lon[round(lon,3)]]=value
    if metric in ("tmin","tmax"):
        cmap=colormaps["RdYlBu_r"]
        norm=Normalize(vmin=-12,vmax=32)
        unit="°C"
    elif metric=="gust":
        cmap=colormaps["turbo"]
        norm=Normalize(vmin=0,vmax=130)
        unit="km/h"
    else:
        cols=("#bfeaff","#67caff","#2d83d0","#2255ac","#29a073",
              "#85c94b","#f5dc42","#f9a03c","#d94f59","#983a8a")
        cmap=ListedColormap(cols)
        norm=BoundaryNorm([0,.2,.5,1,2,4,7,12,20,35,60],cmap.N)
        unit="mm"
    title="ARÔME France" if model=="arome" else "ICON Europe"
    fig=plt.figure(figsize=(10,10),dpi=115,facecolor="#09233e")
    ax=france_axes(fig)
    ax.add_feature(cfeature.OCEAN,facecolor="#0d3656",zorder=0)
    ax.add_feature(cfeature.LAND,facecolor="#e3e9e2",zorder=0)
    surface=draw_surface(ax,coords,values,metric,cmap,norm)
    ax.coastlines("110m",linewidth=.75,color="#223646",zorder=3)
    ax.add_feature(cfeature.BORDERS,linewidth=.65,edgecolor="#334c60",zorder=3)
    protected=labels(ax,coords,values,metric)
    if weather_codes:
        symbols(ax,coords,weather_codes,protected,max_icons=29)
    cb=fig.colorbar(surface,ax=ax,orientation="horizontal",shrink=.74,pad=.04)
    cb.set_label(unit,color="white",fontsize=9)
    cb.ax.tick_params(colors="white",labelsize=8)
    fig.text(.07,.955,"KFS MÉTÉO   /FRANCE  •  COURT TERME",fontsize=15,
             weight="bold",color="#f3fbff")
    fig.text(.07,.910,f"{title} | {SHORT_LABELS[metric]} | J+{day}",
             color="#76dcf0",fontsize=15,weight="bold")
    day_label=start.astimezone(PARIS_ZONE).strftime("%d/%m/%Y")
    fig.text(.07,.870,day_label+" · "+("journée complète" if coverage=="complete" else
             "période partielle"),color="#cde6ef",fontsize=11)
    fig.text(.07,.072,"Couleurs interpolées entre échantillons ~25–35 km (pas la grille native).",
             color="#d2e4f2",fontsize=9)
    fig.text(.07,.044,"Intervalle UTC "+start.strftime("%d/%m %Hh")+" – "+
             end.strftime("%d/%m %Hh")+" | run modèle "+str(run or "non vérifié"),
             color="#c9d8e6",fontsize=8)
    filename=f"daily-{model}-{metric}-d{day}.png"
    target=SHORT_OUT/filename
    from kfs_zoom_detail import samples,geometry,weather_samples
    detail=samples(coords,values,.38,metric=metric);detail["geometry"]=geometry(ax)
    if metric in ("tmin","tmax"):
        detail["weather"]=weather_samples(coords,weather_codes,.38);detail["weather_schema"]=1
    fig.savefig(target,dpi=115,facecolor=fig.get_facecolor())
    plt.close(fig)
    if target.stat().st_size<12000:
        raise RuntimeError("Image courte invalide "+filename)
    return {"filename":filename,"size_bytes":target.stat().st_size,
            "date":day_label,"coverage":coverage,**({"detail":detail} if detail is not None else {}),
            "url":"https://almet27.github.io/kfs-meteo-cartes/forecast-maps/france/shortterm-daily/"+filename}

def generate_short_daily(model,data,coords,run,document):
    h=data[0]["hourly"]
    timestamps=[short_utc(v) for v in h["time"][:48]]
    today=datetime.now(timezone.utc).astimezone(PARIS_ZONE).date()
    days={}
    for d in range(3):
        day=today+__import__("datetime").timedelta(days=d)
        indices=[i for i,t in enumerate(timestamps) if t.astimezone(PARIS_ZONE).date()==day]
        if len(indices)<4:
            continue
        begin=timestamps[indices[0]]
        finish=timestamps[indices[-1]]
        hours=[t.astimezone(PARIS_ZONE).hour for t in (begin,finish)]
        coverage="complete" if len(indices)>=24 and hours[0]==0 and hours[-1]==23 else "partial"
        maps={}
        day_weather=get_wmo_codes(data,indices)
        for metric,key in SHORT_SOURCE.items():
            aggregate="min" if metric=="tmin" else "max" if metric in ("tmax","gust") else "sum"
            values=short_daily_values(data,indices,key,aggregate)
            if metric=="rain" and model=="icon_eu":
                # Pour ICON, "rain" représente la pluie stratiforme.
                # Les averses convectives sont un champ horaire séparé.
                showers=short_daily_values(data,indices,"showers","sum")
                values=np.where(np.isfinite(values)&np.isfinite(showers),
                                values+showers,np.nan)
            if np.isfinite(values).sum()<int(.8*len(coords)):
                continue
            maps[metric]=short_plot_daily(model,metric,d,coords,values,
                coverage,begin,finish,run,day_weather)
        if maps:
            days[str(d)]={"date":day.isoformat(),"coverage":coverage,
                "start_utc":begin.isoformat(),"end_utc":finish.isoformat(),
                "hours":len(indices),"maps":maps}
            # Reuse existing hourly data for departmental gust alerts, no extra API calls.
            gust_values=short_daily_values(data,indices,"wind_gusts_10m","max")
            days[str(d)]["gust_points"]=[[float(lat),float(lon),round(float(v),1),float(row["elevation"])]
                for (lat,lon),v,row in zip(coords,gust_values,data)
                if np.isfinite(v) and isnum(row.get("elevation"))]
    document["models"][model]={"name":CODES[model],"run_utc":run,"days":days}

def load_catalog(path,defaults):
    try:
        old=json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(old.get("models"),dict):raise ValueError("Invalid catalog")
        return {**defaults,**old}
    except (OSError,ValueError,TypeError):
        return defaults

def main():
    global OUT, SHORT_OUT
    timestamp=datetime.now(timezone.utc)
    prune()
    coords=points()
    risk_out,daily_out=OUT,SHORT_OUT
    daily_document=load_catalog(daily_out/"latest.json",{"schema":1,"not_native_grid":True,"models":{}})
    document=load_catalog(risk_out/"latest.json",{"schema":1,"model_runs":{},
      "source":"Open-Meteo, modèles natifs ARÔME France et DWD ICON Europe",
      "spatial_sampling":"Points terrestres esp. 0.38° lon / 0.32° lat ; pas une grille native",
      "not_official_warning":True,"not_thunderstorm_probability":True,
      "horizons":[6,12,24,36,48],"models":{}})
    successes=[]
    daily_changed=False
    for model in CODES:
        try:
            source=get_run(model,META[model])
            previous=document.get("model_runs",{}).get(model,{})
            # Keep valid products for the same source run; forced rerender on push/manual.
            import os
            if os.getenv("GITHUB_EVENT_NAME")=="schedule" and previous.get("run_utc")==source["run_utc"]:
                print("KFS_REGIONAL_NO_NEW_RUN",model,flush=True)
                continue
            window=utc_hour()
            data=fetch_model(model,coords,source["run_utc"],window)
            if utc_hour()!=window:
                raise RuntimeError("Fenêtre horaire changée : conserver les cartes précédentes")
            with TemporaryDirectory() as tmp:
                OUT=Path(tmp)/"risques";OUT.mkdir()
                SHORT_OUT=Path(tmp)/"daily";SHORT_OUT.mkdir()
                views={}
                for period in PERIODS:
                    values=compute(model,data,period)
                    window_weather=get_wmo_codes(data,range(period[0],period[1]))
                    for kind in ("orage","neige_sol"):
                        key=kind+"_h"+str(period[1])
                        views[key]=plot(model,kind,period,coords,values[kind],timestamp,window_weather)
                native_icon=(model=="icon_eu" and daily_document["models"].get(model,{}).get("source")=="DWD Open Data") or (model=="arome" and daily_document["models"].get(model,{}).get("source")=="Météo-France Open Data" and any(day.get("date","")>=datetime.now(PARIS_ZONE).date().isoformat() for day in daily_document["models"].get(model,{}).get("days",{}).values()))
                staged_daily={"models":{}}
                if not native_icon:
                    try:
                        generate_short_daily(model,data,coords,source["run_utc"],staged_daily)
                    except Exception as exc:
                        print("KFS_FRANCE_SHORT_DAILY_ERROR",model,str(exc)[:200],flush=True)
                if get_run(model,META[model])!=source:
                    raise RuntimeError("Run source changé pendant le téléchargement")
                for p in OUT.glob("*.png"):shutil.copy2(p,risk_out/p.name)
                document["models"][model]={"name":CODES[model],"fields":list(COMMON+EXTRA[model]),
                    "maps":views,"generated_utc":timestamp.isoformat()}
                document.setdefault("model_runs",{})[model]=source
                product=staged_daily["models"].get(model,{})
                if product.get("days"):
                    for p in SHORT_OUT.glob("*.png"):shutil.copy2(p,daily_out/p.name)
                    product.update(source="Open-Meteo",native_grid=False,generated_utc=timestamp.isoformat())
                    daily_document["models"][model]=product
                    daily_changed=True
                successes.append(model)
                print("KFS_FRANCE_RISK_MODEL_OK",model,len(coords),"points",flush=True)
        except Exception as exc:
            print("KFS_FRANCE_MODEL_DEFERRED",model,type(exc).__name__,str(exc)[:250],flush=True)
        finally:
            OUT,SHORT_OUT=risk_out,daily_out
    if successes:
        document["generated_utc"]=timestamp.isoformat()
        (OUT/"latest.json").write_text(json.dumps(document,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    if daily_changed:
        daily_document["generated_utc"]=timestamp.isoformat()
        daily_document["source"]="ARÔME via Open-Meteo ; ICON-EU via DWD Open Data ou Open-Meteo (source par modèle)"
        (SHORT_OUT/"latest.json").write_text(json.dumps(daily_document,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print("KFS_FRANCE_MODELS_PUBLISHED",successes,flush=True)
    if not successes:
        print("KFS_FRANCE_NO_NEW_PRODUCTS; previous valid maps retained",flush=True)

if __name__=="__main__":
    import os
    if os.getenv("GITHUB_EVENT_NAME")=="push":
        print("KFS code push: validation only; no forecast downloads",flush=True)
        raise SystemExit(0)
    main()
