#!/usr/bin/env python3
"""KFS — analyse géoréférencée des signaux météo aux échéances /tendance.

Les seuils sont des repères graphiques, PAS une vigilance ni une prévision de crue.
La carte synoptique et les marqueurs sont produits avec les mêmes coordonnées
géographiques et les mêmes runs ECMWF vérifiés.
"""
from __future__ import annotations
import json
import math
import time
import signal
from urllib.parse import urlencode
from urllib.request import urlopen
from pathlib import Path
from datetime import datetime, timezone, timedelta
import numpy as np
import xarray as xr
from ecmwf.opendata import Client

# Hard deadline for optional phase retrieval, independent of HTTP retry delays.
class PhaseDeadline(BaseException):
    pass

def phase_timeout(signum, frame):
    raise PhaseDeadline("Budget de récupération sf dépassé (25 s)")
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patheffects as pe
import cartopy.crs as ccrs
import cartopy.feature as cfeature
from kfs_synoptic_overlays import premium_pictogram, t850_celsius, AIR_STOPS
from cartopy.io import shapereader
from shapely.geometry import Point, box
from shapely.ops import unary_union
from shapely.prepared import prep
from matplotlib.colors import LinearSegmentedColormap, Normalize
from matplotlib.cm import ScalarMappable
from matplotlib.offsetbox import AnnotationBbox, DrawingArea
from matplotlib.patches import Circle, FancyBboxPatch, PathPatch
from matplotlib.lines import Line2D
from matplotlib.path import Path as MplPath

OUT=Path("forecast-maps/tendance")
EU=Path("forecast-maps/europe")
OUT.mkdir(parents=True,exist_ok=True)
STAGES=[("j3",72,"ifs"),("j7",168,"ifs"),("j10",240,"ifs"),("j15",360,"ifs")]
GEOGRAPHY=(-45,35,31,75)
FOCUS=(-10,12,41,53)
FR_GEOGRAPHY=(-9,14,40,53)
_FR_MASK=None
CATEGORIES=("neige","verglas","orage","tempete","gel","canicule","inondation","pluie_forte")
COLORS={"vent_fort":"#FFCE66","tempete":"#FB765A","pluie_forte":"#37CFFF","neige":"#BCEBFF"}
SNOW_ALT_MAX_M=500
RED_MARKER_THRESHOLDS={"vent_fort":100.0,"pluie_forte":50.0,"neige":2.0,"gel":10.0}


def red_marker(mark):
    """Independent graphic severity threshold, not an official warning."""
    kind=mark["kind"]
    threshold=RED_MARKER_THRESHOLDS.get(kind)
    if threshold is None:return False
    value=float(mark["value"])
    if kind=="gel":return value<=-threshold
    return value>threshold if kind=="pluie_forte" else value>=threshold
ELEVATION_ENDPOINT="https://api.open-meteo.com/v1/elevation"
_TERRAIN_CACHE={}
_LAND_GEOMETRY=None

def when(value):
    return datetime.fromisoformat(value.replace("Z","+00:00")).astimezone(timezone.utc)

def load(path,name):
    ds=xr.open_dataset(path,engine="cfgrib",backend_kwargs={"indexpath":""})
    try:
        ids={"fg10":49,"mn2t3":228027,"mn2t6":122}
        if name in ids:
            matches=[v for v in ds.data_vars.values() if int(v.attrs.get("GRIB_paramId",-1))==ids[name]]
            if len(matches)!=1:raise ValueError("Champ ECMWF non identifiable : "+name)
            z=matches[0].squeeze().load()
        else:
            z=ds[name].squeeze().load()
        lon=((np.asarray(z.longitude.values,dtype=float)+180)%360)-180
        lat=np.asarray(z.latitude.values,dtype=float)
        field=np.asarray(z.values,dtype=float)
        run=np.datetime_as_string(np.asarray(z.time.values),unit="m")+"Z"
        if lon.ndim!=1 or lat.ndim!=1 or field.ndim!=2:raise ValueError("GRIB grid not regular lat-lon")
        ix=np.argsort(lon)
        iy=np.argsort(lat)
        return lon[ix],lat[iy],field[np.ix_(iy,ix)],run,str(z.attrs.get("units",""))
    finally:ds.close()

def acquire(client,model,step,run,parameters,variables,name):
    dest=OUT/("temp-risk-"+model+"-"+str(step)+"-"+name+".grib2")
    try:
        client.retrieve(date=run.strftime("%Y-%m-%d"),time=run.hour,
                        stream="oper",type="fc",step=step,
                        param=parameters,target=str(dest),**variables)
        return [load(dest,var) for var in (parameters if False else name.split(","))]
    finally:dest.unlink(missing_ok=True)

def single(client,model,step,run,parameter,variable,level=None):
    dest=OUT/("temp-risk-"+model+"-"+str(step)+"-"+variable+".grib2")
    try:
        options={"levelist":level} if level else {}
        client.retrieve(date=run.strftime("%Y-%m-%d"),time=run.hour,
                        stream="oper",type="fc",step=step,param=parameter,
                        target=str(dest),**options)
        return load(dest,variable)
    finally:dest.unlink(missing_ok=True)

def mm_factor(unit):
    v=unit.lower().replace(" ","").replace("**","^")
    if v in {"m","metre","meter","mofwaterequivalent"}:return 1000
    if v in {"kgm^-2","kg/m^2","kgm-2","mm","kgm^(-2)"}:return 1
    raise ValueError("Unité de cumul non reconnue : "+unit)

def verify(ref,fields):
    for v in fields:
        if not (np.array_equal(ref[0],v[0]) and np.array_equal(ref[1],v[1])):
            raise RuntimeError("Grilles incompatibles")
        if when(ref[3])!=when(v[3]):raise RuntimeError("Runs GRIB non synchronisés")

def peaks(lon,lat,field,threshold,kind,limit=3,km=210,bounds=FOCUS):
    ys,xs=np.where(np.isfinite(field) & (field>=threshold))
    points=[]
    land=land_geometry() if kind=="gel" else None
    for j,i in zip(ys,xs):
        x,y=float(lon[i]),float(lat[j])
        if not (bounds[0]<=x<=bounds[1] and bounds[2]<=y<=bounds[3]):continue
        if land is not None and not land.intersects(Point(x,y)):continue
        points.append((float(field[j,i]),x,y))
    points.sort(reverse=True)
    chosen=[]
    for value,x,y in points:
        if all(distance_km(x,y,p["lon"],p["lat"])>=km for p in chosen):
            chosen.append({"lon":round(x,2),"lat":round(y,2),"value":-value if kind=="gel" else round(value,1),"kind":kind})
        if len(chosen)>=limit:break
    return chosen

def distance_km(lon1,lat1,lon2,lat2):
    y1,y2=math.radians(lat1),math.radians(lat2)
    a=math.sin((y2-y1)/2)**2+math.cos(y1)*math.cos(y2)*math.sin(math.radians(lon2-lon1)/2)**2
    return 12742*math.asin(min(1,math.sqrt(a)))

def status(v,low,high):
    if v is None:return "indisponible"
    return "marque" if v>=high else "possible" if v>=low else "absent"



def land_geometry():
    """Coastline filter: the ocean must not count as lowland snowfall."""
    global _LAND_GEOMETRY
    if _LAND_GEOMETRY is None:
        _LAND_GEOMETRY=prep(unary_union(list(cfeature.LAND.geometries())))
    return _LAND_GEOMETRY

def fetch_elevations(coords):
    """Copernicus DEM GLO-90 from Open-Meteo; at most 100 positions/request.

    Querying candidate grid cells (not a whole continent) keeps requests light.
    An API failure never silently classifies unverified mountain snow as lowland.
    """
    missing=[(lon,lat) for lon,lat in coords if (lon,lat) not in _TERRAIN_CACHE]
    for start in range(0,len(missing),95):
        batch=missing[start:start+95]
        params=urlencode({
            "latitude":",".join(f"{lat:.3f}" for lon,lat in batch),
            "longitude":",".join(f"{lon:.3f}" for lon,lat in batch)
        })
        error=None
        for trial in range(3):
            try:
                with urlopen(ELEVATION_ENDPOINT+"?"+params,timeout=24) as resp:
                    values=json.load(resp).get("elevation")
                if not isinstance(values,list) or len(values)!=len(batch):
                    raise RuntimeError("Nombre d'altitudes incohérent")
                for key,elev in zip(batch,values):
                    if not isinstance(elev,(float,int)) or not math.isfinite(elev):
                        raise RuntimeError("Altitude absente ou invalide")
                    _TERRAIN_CACHE[key]=float(elev)
                error=None
                break
            except Exception as exc:
                error=exc
                time.sleep(1+trial*2)
        if error is not None:
            raise RuntimeError("Altitude Copernicus non accessible : "+str(error)[:140])
    return {key:_TERRAIN_CACHE[key] for key in coords}

def snow_off_mountain(lon,lat,snow):
    """Evaluate snow on sampled grid maxima with independent 90-m terrain data.

    Samples at most one model-grid maximum per 0.5-degree cell, over land.
    A maximum from mountains cannot drive the 'lowland' risk label.
    """
    ys,xs=np.where(np.isfinite(snow)&(snow>=0.5))
    land=land_geometry()
    selected_cells={}
    for j,i in zip(ys,xs):
        x,y=float(lon[i]),float(lat[j])
        if not (FOCUS[0]<=x<=FOCUS[1] and FOCUS[2]<=y<=FOCUS[3]):
            continue
        if not land.intersects(Point(x,y)):
            continue
        key=(int(math.floor(x*2)),int(math.floor(y*2)))
        value=float(snow[j,i])
        if key not in selected_cells or value>selected_cells[key][0]:
            selected_cells[key]=(value,x,y)
    candidates=sorted(selected_cells.values(),reverse=True)
    if not candidates:
        return [],{"status":"absent","max":0.0,"unit":"mm équiv. eau/6h",
                   "reason":"Pas de neige ≥ 0,5 mm/6h sur le domaine terrestre"}
    # Keep a geographically broad sample, including potential weak snowfall in plains.
    # Avoid declaring all snow relief-only if lowlands have not been evaluated.
    if len(candidates)>500:
        return [],{"status":"indisponible","reason":"Échantillon terrain trop vaste : vérification incomplète"}
    elevations=fetch_elevations([(x,y) for value,x,y in candidates])
    low=[]
    high=[]
    for value,x,y in candidates:
        elev=elevations[(x,y)]
        record={"lon":round(x,2),"lat":round(y,2),"value":round(value,1),
                "kind":"neige","altitude_m":round(elev)}
        if elev<=SNOW_ALT_MAX_M:
            low.append(record)
        else:
            high.append(record)
    # A valley below 500 m can still lie in the Alps/Pyrenees.
    # Exclude snowfall on the mountainous surroundings, not only high peaks.
    if low:
        neighbours=[]
        around={}
        for p in low:
            key=(p["lon"],p["lat"])
            offsets=((0.25,0),(-0.25,0),(0,0.20),(0,-0.20),
                     (0.18,0.15),(-0.18,0.15),(0.18,-0.15),(-0.18,-0.15))
            pts=[(round(p["lon"]+dx,3),round(p["lat"]+dy,3)) for dx,dy in offsets]
            around[key]=pts
            neighbours.extend(pts)
        # Elevations must be verifiable; don't count an unknown mountain valley as plain.
        adjacent=fetch_elevations(list(dict.fromkeys(neighbours)))
        plains=[]
        for p in low:
            nearby=max(adjacent[c] for c in around[(p["lon"],p["lat"])])
            if nearby>=1200 and nearby-p["altitude_m"]>=400:
                p["terrain_context"]="zone montagneuse (relief voisin élevé)"
                high.append(p)
            else:
                p["terrain_context"]="hors relief marqué"
                plains.append(p)
        low=plains
    highest=max((p["value"] for p in low),default=0)
    if highest>=2:st="marque"
    elif highest>=0.5:st="possible"
    elif high:st="relief_uniquement"
    else:st="absent"
    markers=[]
    for p in sorted(low,key=lambda p:p["value"],reverse=True):
        if all(distance_km(p["lon"],p["lat"],q["lon"],q["lat"])>=180 for q in markers):
            markers.append(p)
        if len(markers)>=20:break
    return markers,{"status":st,"max":round(highest,1),"unit":"mm équiv. eau/6h",
        "reason":f"Neige hors relief ≤ {SNOW_ALT_MAX_M} m, hors vallée de montagne (Copernicus GLO-90) ; relief : "+str(len(high))+" zones échantillonnées",
        "mountain_signal":bool(high), "mountain_max":round(max((p["value"] for p in high),default=0),1),
        "lowland_sample_count":len(low),"highland_sample_count":len(high),
        "terrain_source":"Copernicus DEM GLO-90 via Open-Meteo"}

def weather_pictogram(kind):
    """Premium independent icon, no background circle."""
    return premium_pictogram(kind)

def metropolitan_outline():
    """Natural Earth 50 m: mainland France and Corsica, not overseas territories."""
    source=shapereader.natural_earth(resolution="50m",category="cultural",name="admin_0_countries")
    records=[rec.geometry for rec in shapereader.Reader(source).records()
             if rec.attributes.get("ADM0_A3")=="FRA" or rec.attributes.get("ADMIN")=="France"]
    if not records:raise RuntimeError("Contour France introuvable")
    return unary_union(records).intersection(box(-6.5,41.0,10.0,52.0))


def render(id,run,fields,marks,risks,france=False):
    # Europe: synoptic fields only; keep hazard diagnostics but draw pictograms only on France.
    marks = marks if france else []
    # The padded source domain covers the curved edges of the conformal map.
    # It does not change the geographic mask used for risk statistics.
    geography=(-25,30,32,62) if france else (-100,100,15,89)
    lon,lat=fields["msl"][0],fields["msl"][1]
    msl=fields["msl"][2]/100.0
    gh=fields["gh"][2]/10.0
    ix=np.flatnonzero((lon>=geography[0])&(lon<=geography[1]))
    iy=np.flatnonzero((lat>=geography[2])&(lat<=geography[3]))
    xx,yy=lon[ix],lat[iy]
    pres=msl[np.ix_(iy,ix)]
    geop=gh[np.ix_(iy,ix)]
    fig=plt.figure(figsize=(16,9 if france else 7),dpi=100,facecolor="#E7E9EC")
    # Lambert conformal conic: equal projected scales, no horizontal stretching.
    projection=ccrs.LambertConformal(central_longitude=2.5 if france else -12,
        central_latitude=46.5 if france else 58.0,
        standard_parallels=(44,49) if france else (37,65))
    ax=fig.add_axes([0,0,1,1],projection=projection)
    half_height=710000 if france else 2350000
    half_width=half_height*16/(9 if france else 7)
    ax.set_xlim(-half_width,half_width)
    ax.set_ylim(-half_height,half_height)
    ax.set_aspect("equal",adjustable="box")
    # Neutral cartographic base; genuine T850 colours remain dominant.
    ax.set_facecolor("#E7E9EC")
    ax.add_feature(cfeature.OCEAN,facecolor="#E7E9EC",zorder=0)
    ax.add_feature(cfeature.LAND,facecolor="#DADDE0",zorder=1)
    temp850=t850_celsius(fields["t850"][2],fields["t850"][4])
    tc=temp850[np.ix_(iy,ix)]
    palette=LinearSegmentedColormap.from_list("kfs_t850_masses_d_air",AIR_STOPS)
    temp_norm=Normalize(vmin=-20,vmax=20)
    ax.contourf(xx,yy,tc,levels=np.arange(-20,21,1),
                cmap=palette,norm=temp_norm,alpha=.92,
                extend="both",transform=ccrs.PlateCarree(),zorder=2)
    # Keep subtle 500-hPa height contours but do NOT use them as heat colours.
    ax.contour(xx,yy,geop,levels=np.arange(470,610,10),
               colors="#EDF6FF",linewidths=.42,linestyles="dashed",
               alpha=.12,transform=ccrs.PlateCarree(),zorder=3)
    # Légende T850 déplacée sous la carte, dans l'infographie finale.
    # Cyan precipitation veils are derived only from the 6-hour model field.
    if "rain6h" in fields:
        rr=fields["rain6h"][2][np.ix_(iy,ix)]
        shade=np.ma.masked_where(~np.isfinite(rr)|(rr<2),rr)
        if np.ma.count(shade):
            ax.contourf(xx,yy,shade,levels=[2,5,10,20,40,80,160],
                        colors=["#42BDF2","#22B8ED","#009BC9","#1579BA","#2869AD","#4458AB"],
                        alpha=.25,extend="max",transform=ccrs.PlateCarree(),zorder=5)
    cs=ax.contour(xx,yy,pres,levels=np.arange(940,1061,5),
                  colors="white",linewidths=1.05,transform=ccrs.PlateCarree(),zorder=7)
    labels=ax.clabel(cs,fmt="%d",inline=True,fontsize=8,colors="white",zorder=8)
    for a in labels:
        a.set_fontweight("bold")
        a.set_path_effects([pe.Stroke(linewidth=2.5,foreground="#173147",alpha=.65),pe.Normal()])
    ax.coastlines("50m",linewidth=.85 if france else .65,color="#191919",zorder=10)
    ax.add_feature(cfeature.BORDERS.with_scale("50m"),linewidth=.9 if france else .85,
                   edgecolor="#171717",alpha=.95,zorder=10)
    # The contrast outline remains readable on cold and warm T850 colours;
    # no opaque land fill is added over the meteorological fields.
    outline=metropolitan_outline()
    ax.add_geometries([outline],ccrs.PlateCarree(),facecolor="none",
                      edgecolor="#173147",linewidth=3.4 if france else 2.8,
                      alpha=.92,zorder=11)
    ax.add_geometries([outline],ccrs.PlateCarree(),facecolor="none",
                      edgecolor="#171717",linewidth=1.55 if france else 1.3,
                      alpha=.98,zorder=12)
    # D/H at genuine local MSL pressure extrema, never fabricated.
    # Require a surrounding pressure contrast and enough room for the label.
    centres=[]
    dy=max(1,round(3.0/abs(float(yy[1]-yy[0]))))
    dx=max(1,round(4.0/abs(float(xx[1]-xx[0]))))
    for low in (True,False):
        order=np.argsort(pres,axis=None)
        if not low:order=order[::-1]
        count=0
        for n in order:
            j,i=np.unravel_index(n,pres.shape)
            if j<dy or i<dx or j>=len(yy)-dy or i>=len(xx)-dx:continue
            x,y=float(xx[i]),float(yy[j])
            bounds=FR_GEOGRAPHY if france else (-72,42,30,80)
            if not (bounds[0]<=x<=bounds[1] and bounds[2]<=y<=bounds[3]):continue
            v=float(pres[j,i])
            if (low and v>1010) or (not low and v<1018):break
            patch=pres[j-dy:j+dy+1,i-dx:i+dx+1]
            extremum=float(np.min(patch) if low else np.max(patch))
            if abs(v-extremum)>.02:continue
            edge=np.concatenate((patch[0,:],patch[-1,:],patch[:,0],patch[:,-1]))
            if (float(np.mean(edge))-v if low else v-float(np.mean(edge)))<2.0:continue
            if any(distance_km(x,y,a,b)<950 for a,b in centres):continue
            if any(distance_km(x,y,m["lon"],m["lat"])<400 for m in marks):continue
            for text,offset,size in (("D" if low else "H",(0,7),27),(f"{v:.0f} hPa",(0,-18),11)):
                artist=ax.annotate(text,xy=(x,y),xycoords=ccrs.PlateCarree()._as_mpl_transform(ax),
                   xytext=offset,textcoords="offset points",ha="center",va="center",
                   color="white",fontweight="bold",fontsize=size,zorder=14)
                artist.set_path_effects([pe.Stroke(linewidth=3,foreground="#173147",alpha=.8),pe.Normal()])
            centres.append((x,y));count+=1
            if count==2:break
    for mark in marks:
        x,y=mark["lon"],mark["lat"]
        icon=weather_pictogram(mark["kind"])
        pin=AnnotationBbox(icon,(x,y),
                           xycoords=ccrs.PlateCarree()._as_mpl_transform(ax),
                           box_alignment=(0.5,0.5),frameon=False,pad=0,zorder=18)
        ax.add_artist(pin)
        # Seuil graphique rouge indépendant du statut de risque du bulletin.
        if red_marker(mark):
            ax.annotate("!",xy=(x,y),
                        xycoords=ccrs.PlateCarree()._as_mpl_transform(ax),
                        xytext=(13,13),textcoords="offset points",
                        ha="center",va="center",fontsize=15,fontweight="bold",
                        color="#FFFFFF",zorder=25,
                        bbox={"boxstyle":"circle,pad=0.22","fc":"#D92D41",
                              "ec":"#FFFFFF","lw":1.5})
    fn=OUT/("tendance-risques-fond-"+("france-" if france else "")+id+".png")
    fig.savefig(fn,dpi=100,facecolor=fig.get_facecolor(),pad_inches=0)
    plt.close(fig)
    return fn

def france_mask(x,y):
    """Natural Earth country polygon, mainland France and Corsica only."""
    global _FR_MASK
    if _FR_MASK is not None:return _FR_MASK
    source=shapereader.natural_earth(resolution="50m",category="cultural",name="admin_0_countries")
    records=[rec.geometry for rec in shapereader.Reader(source).records()
             if rec.attributes.get("ADM0_A3")=="FRA" or rec.attributes.get("ADMIN")=="France"]
    if not records:raise RuntimeError("Contour France introuvable")
    shape=prep(unary_union(records))
    mask=np.zeros((len(y),len(x)),dtype=bool)
    for j in np.flatnonzero((y>=41)&(y<=52)):
        for i in np.flatnonzero((x>=-6)&(x<=10)):
            mask[j,i]=shape.intersects(Point(float(x[i]),float(y[j])))
    if mask.sum()<100:raise RuntimeError("Contour France incomplet")
    _FR_MASK=mask
    return mask

def synoptic_consensus(fields, step, run):
    """Blend genuine synoptic fields at an identical UTC validity.
    IFS hazards stay separate. A strong disagreement is reported, not hidden.
    Every additional field must cover the full projected map domain.
    """
    valid=run+timedelta(hours=step)
    atlas=json.loads((EU/"metadata.json").read_text(encoding="utf-8"))
    noaa=json.loads((EU/"noaa-metadata.json").read_text(encoding="utf-8"))
    base_weights={72:{"ifs":.50,"aifs-single":.30,"gfs":.20},
                  168:{"ifs":.40,"aifs-single":.40,"gfs":.20},
                  240:{"ifs":.40,"aifs-single":.20,"gfs":.30},
                  360:{"ifs":.20,"aifs-single":.30,"gfs":.40}}[step]
    candidates={"ifs":[run],
                "aifs-single":[when(atlas["runs_utc"]["aifs-single"][str(step)]),run],
                "gfs":[when(noaa["runs_utc"]["gfs"][str(step)]),run]}
    lon,lat=fields["msl"][:2]
    ix=np.flatnonzero((lon>=-100)&(lon<=100))
    iy=np.flatnonzero((lat>=15)&(lat<=89))
    target_lon,target_lat=lon[ix],lat[iy]
    names=("msl","gh","t850")
    reference={k:np.asarray(fields[k][2][np.ix_(iy,ix)],dtype=float) for k in names}
    # Units: Pa, geopotential height metres, K.
    if not all(np.isfinite(v).all() for v in reference.values()):
        return fields,{"method":"ifs_reference","models":["ifs"],"weights":{"ifs":1.0},
                       "reason":"Grille de référence incomplète"}
    active={"ifs":reference}
    used_runs={"ifs":run.isoformat()}
    excluded={}
    def regrid(x,y,v):
        x=np.asarray(x,dtype=float);y=np.asarray(y,dtype=float);v=np.asarray(v,dtype=float)
        a=np.argsort(x);b=np.argsort(y)
        x=x[a];y=y[b];v=v[np.ix_(b,a)]
        if np.any(np.diff(x)<=0) or np.any(np.diff(y)<=0):
            raise ValueError("Coordonnées non uniques")
        if x[0]>target_lon[0] or x[-1]<target_lon[-1] or y[0]>target_lat[0] or y[-1]<target_lat[-1]:
            raise ValueError("Couverture géographique incomplète")
        out=xr.DataArray(v,coords={"lat":y,"lon":x},dims=("lat","lon")).interp(
            lat=target_lat,lon=target_lon).values
        if not np.isfinite(out).all():raise ValueError("Grille interpolée incomplète")
        return out
    def noaa_field(key,issue,lead,product,pattern):
        from herbie import Herbie
        dataset=Herbie(issue.replace(tzinfo=None),model=key,product=product,
                       fxx=lead,verbose=False).xarray(pattern,remove_grib=True)
        if not isinstance(dataset,xr.Dataset) or len(dataset.data_vars)!=1:
            raise ValueError("Champ NOAA non unique")
        try:
            d=next(iter(dataset.data_vars.values())).squeeze()
            for coord,expected in (("time",issue),("valid_time",valid)):
                if coord not in d.coords or np.asarray(d[coord].values).size!=1:
                    raise ValueError("Horodatage GRIB absent")
                actual=np.asarray(d[coord].values).astype("datetime64[s]").reshape(-1)[0]
                if actual!=np.datetime64(expected.replace(tzinfo=None),"s"):
                    raise ValueError("Cycle ou validité NOAA incorrecte")
            x=(np.asarray(d.longitude.values)+180)%360-180
            y=np.asarray(d.latitude.values)
            return x,y,np.asarray(d.transpose("latitude","longitude").values)
        finally:dataset.close()
    for key in ("aifs-single","gfs"):
        errors=[]
        for issue in dict.fromkeys(candidates[key]):
            try:
                lead=int((valid-issue).total_seconds()/3600)
                if issue+timedelta(hours=lead)!=valid or not 0<=lead<=384:
                    raise ValueError("Échéance non alignée")
                if abs((run-issue).total_seconds())>24*3600:
                    raise ValueError("Cycle trop éloigné")
                got={}
                if key=="aifs-single":
                    client=Client(source="ecmwf",model=key,resol="0p25",maximum_retries=2,retry_after=5)
                    for name,param,var,level in (("msl","msl","msl",None),("gh","gh","gh",500),("t850","t","t",850)):
                        g=single(client,key,lead,issue,param,var,level)
                        if when(g[3])!=issue:raise ValueError("Cycle ECMWF incorrect")
                        got[name]=regrid(g[0],g[1],g[2])
                else:
                    for name,pattern in (("msl",":PRMSL:mean sea level:"),
                          ("gh",":HGT:500 mb:"),("t850",":TMP:850 mb:")):
                        x,y,v=noaa_field(key,issue,lead,"pgrb2.0p25",pattern)
                        got[name]=regrid(x,y,v)
                if not (90000<np.median(got["msl"])<110000 and
                        4000<np.median(got["gh"])<6500 and 150<np.median(got["t850"])<340):
                    raise ValueError("Unités synoptiques non plausibles")
                active[key]=got
                used_runs[key]=issue.isoformat()
                break
            except Exception as exc:
                errors.append(str(exc)[:160])
                print("Consensus KFS : tentative",key,issue,str(exc)[:160],flush=True)
        if key not in active:excluded[key]=" | ".join(errors)
    if set(active)!=set(base_weights):
        return fields,{"method":"ifs_reference","models":["ifs"],"weights":{"ifs":1.0},
                       "excluded":excluded,"reason":"Trois grilles complètes nécessaires à validité identique"}
    weights=dict(base_weights)
    area=np.broadcast_to(np.cos(np.radians(target_lat))[:,None],reference["msl"].shape)
    scales={"msl":1200.0,"gh":120.0,"t850":5.0}
    def distance(a,b):
        return math.sqrt(sum(np.average(((active[a][k]-active[b][k])/scales[k])**2,
                         weights=area) for k in names)/len(names))
    spread=max(distance(a,b) for a in active for b in active)
    bonus=None
    if step in (240,360):
        # Accord actuel des champs, pas un score prédictif ni une probabilité.
        bonus=min(active,key=lambda a:(sum(base_weights[b]*distance(a,b) for b in active),-base_weights[a]))
        weights[bonus]+=.10
    chosen={k:sum(weights[m]*active[m][k] for m in active) for k in names}
    method="weighted_blend"
    result=dict(fields)
    for name in names:
        original=fields[name]
        v=np.array(original[2],copy=True,dtype=float)
        v[np.ix_(iy,ix)]=chosen[name]
        result[name]=(original[0],original[1],v,original[3],original[4])
    # Preserve the actual issued fields at fixed grid nodes for out-of-sample verification.
    # Snap to the reference grid, and store exact coordinates (no land downscaling).
    sites = [(48.3904,-4.4861),(50.6292,3.0573),(48.8566,2.3522),
             (48.5734,7.7521),(47.2184,-1.5536),(47.3220,5.0415),
             (45.7772,3.0870),(45.7640,4.8357),(44.8378,-0.5792),
             (43.6047,1.4442),(43.2965,5.3698),(41.9192,8.7386),
             (63,-42),(65,-20),(38,-28),(52,-26),(62,16),(61,34),(55,-5),(42,-10)]
    samples=[]
    for slat,slon in sites:
        i=int(np.argmin(abs(target_lat-slat))); j=int(np.argmin(abs(target_lon-slon)))
        sample={"lat":float(target_lat[i]),"lon":float(target_lon[j]),"fields":{}}
        for key,grid in {**active,"kfs":chosen}.items():
            sample["fields"][key]={"pressure_msl":round(float(grid["msl"][i,j])/100,4),
                                   "temperature_850hpa":round(float(grid["t850"][i,j])-273.15,4),
                                   "geopotential_height_500hpa":round(float(grid["gh"][i,j]),4)}
        samples.append(sample)
    return result,{"method":method,"verification_samples":samples,"models":list(active),"weights":weights,
                   "bonus_model":bonus,"normalized_spread":round(spread,3),
                   "excluded":excluded,"valid_utc":valid.isoformat(),
                   "runs_utc":{"aifs" if k=="aifs-single" else k:v for k,v in used_runs.items()},
                   "t850_france":round(float(np.mean(chosen["t850"][(target_lat>=43)&(target_lat<=50)][:,(target_lon>=-4)&(target_lon<=7)]))-273.15,2),
                   "msl_france":round(float(np.mean(chosen["msl"][(target_lat>=43)&(target_lat<=50)][:,(target_lon>=-4)&(target_lon<=7)]))/100,2),
                   "risk_source":"ifs","weight_method":"Poids KFS configurés ; bonus de 10 points selon accord synoptique actuel"}


def calculate(id,step,model,atlas,now):
    recorded=atlas["runs_utc"][model][str(step)]
    run=when(recorded)
    if run>now+timedelta(hours=1) or now-run>timedelta(hours=48):
        raise RuntimeError("Run de carte trop ancien")
    client=Client(source="ecmwf",model=model,resol="0p25",maximum_retries=2,retry_after=5)
    # Fully aligned synoptic data, maximum 10m gusts and six-hour precipitation.
    f={}
    for key,param,var,lev in (("gh","gh","gh",500),("msl","msl","msl",None),
                               ("tp","tp","tp",None),
                               ("t850","t","t",850)):
        f[key]=single(client,model,step,run,param,var,lev)
    for key,param,var in (("tp_prev","tp","tp"),):
        f[key]=single(client,model,step-6,run,param,var)
    verify(f["msl"],list(f.values()))
    x,y=f["msl"][0],f["msl"][1]
    # IFS 10fg is the maximum since the previous post-processing step.
    # At +72 h, combine the two 3-hour maxima; later stages already span 6 h.
    wind=None
    wind_error=None
    try:
        gusts=[single(client,model,h,run,"10fg","fg10")
               for h in ([step-3,step] if step<=144 else [step])]
        verify(f["msl"],gusts)
        for gust in gusts:
            unit=gust[4].lower().replace(" ","")
            if unit not in {"ms**-1","ms^-1","ms-1","m/s","ms**(-1)"}:
                raise ValueError("Unité rafales inconnue : "+gust[4])
        wind=np.maximum.reduce([g[2] for g in gusts])*3.6
        if not np.all(np.isfinite(wind)) or np.min(wind)<0 or np.max(wind)>400:
            raise ValueError("Rafales 10 m non plausibles")
    except Exception as exc:
        wind=None
        wind_error=str(exc)[:150]
    rainnow=f["tp"][2]*mm_factor(f["tp"][4])
    rainprev=f["tp_prev"][2]*mm_factor(f["tp_prev"][4])
    total=np.maximum(0,rainnow-rainprev)
    if not np.isfinite(total).all():raise RuntimeError("Cumul total non fini")
    rain=snow=None
    snow_errors=[]
    phase_missing=set(atlas.get("unavailable_fields",{}).get(model,{}).get(str(step),[]))
    if phase_missing.intersection({"rain6h","snow6h"}):
        snow_errors.append("Phase déjà signalée indisponible par l'atlas")
    else:
        previous_handler=signal.signal(signal.SIGALRM,phase_timeout)
        try:
            signal.alarm(25)
            sn=single(client,model,step,run,"sf","sf")
            sp=single(client,model,step-6,run,"sf","sf")
            verify(f["msl"],[sn,sp])
            candidate=np.minimum(total,np.maximum(0,sn[2]*mm_factor(sn[4])-sp[2]*mm_factor(sp[4])))
            if not np.isfinite(candidate).all():raise ValueError("Neige non finie")
            snow=candidate;rain=np.maximum(0,total-snow)
        except (Exception,PhaseDeadline) as exc:
            snow_errors.append(str(exc)[:150])
        finally:
            signal.alarm(0)
            signal.signal(signal.SIGALRM,previous_handler)
    if snow is None:print("Phase IFS indisponible",id,"; ".join(snow_errors),flush=True)
    # Actual period minima, not instantaneous T2m or temperature at 850 hPa.
    tmin=None
    cold_error=None
    try:
        name="mn2t3" if step<=144 else "mn2t6"
        mins=[single(client,model,h,run,name,name)
              for h in ([step-3,step] if step<=144 else [step])]
        verify(f["msl"],mins)
        if any(v[4].strip().lower() not in {"k","kelvin"} for v in mins):
            raise ValueError("Unité Tmin non reconnue")
        tmin=np.minimum.reduce([v[2] for v in mins])-273.15
        if not np.all(np.isfinite(tmin)) or np.min(tmin)<-100 or np.max(tmin)>65:
            raise ValueError("Tmin 2 m non plausible")
    except Exception as exc:
        tmin=None
        cold_error=str(exc)[:155]
    cape=None
    try:
        c=single(client,model,step,run,"cape","cape")
        verify(f["msl"],[c])
        if not np.isfinite(c[2]).all() or np.min(c[2])<0 or np.max(c[2])>20000:
            raise ValueError("CAPE non plausible")
        if c[4].lower().replace(" ","") not in {"jkg**-1","jkg^-1","jkg-1","j/kg","jkg**(-1)"}:
            raise ValueError("Unité CAPE inconnue : "+c[4])
        cape=c[2]
    except Exception as exc:
        print("CAPE IFS indisponible",str(exc)[:150],flush=True)
    f["_cape"]=cape
    if rain is not None:f["rain6h"]=(x,y,rain,recorded,"mm")
    # Blend only T850, MSLP and Z500 after all IFS hazard calculations.
    try:
        f,synoptic=synoptic_consensus(f,step,run)
    except Exception as exc:
        synoptic={"method":"ifs_reference","models":["ifs"],"weights":{"ifs":1.0},
                  "reason":str(exc)[:180]}
        print("Consensus carte : repli IFS",str(exc)[:180],flush=True)
    f["_synoptic_consensus"]=synoptic
    args=(id,step,model,recorded,run,f,x,y,wind,wind_error,rain,snow,tmin,cold_error)
    return build_risk(*args,france=False),build_risk(*args,france=True)

def build_risk(id,step,model,recorded,run,f,x,y,wind,wind_error,rain,snow,tmin,cold_error,france=False):
    box=(x>=FOCUS[0])&(x<=FOCUS[1])
    by=(y>=FOCUS[2])&(y<=FOCUS[3])
    region=france_mask(x,y) if france else by[:,None]&box[None,:]
    if france:
        if rain is not None:rain=np.where(region,rain,np.nan)
        if snow is not None:snow=np.where(region,snow,np.nan)
        if wind is not None:wind=np.where(region,wind,np.nan)
        if tmin is not None:tmin=np.where(region,tmin,np.nan)
    vw=float(np.max(wind[region])) if wind is not None else None
    vr=float(np.max(rain[region])) if rain is not None else None
    risks={k:{"status":"indisponible","reason":"Champs spécifiques non disponibles"} for k in CATEGORIES}
    if vw is not None:
        risks["tempete"]={"status":status(vw,50,100),"max":round(vw,1),"unit":"km/h (rafales max 10 m/6 h)",
                          "reason":"Rafales maximales ECMWF IFS des 6 h précédentes, pas une vigilance officielle"}
    else:
        risks["tempete"]={"status":"indisponible","reason":"Champ rafales 10fg indisponible : "+str(wind_error)}
    risks["pluie_forte"]={"status":status(vr,10,20),"max":round(vr,1),"unit":"mm/6h",
                          "reason":"Cumul des 6 heures précédant l'échéance"} if vr is not None else {"status":"indisponible","reason":"Phase IFS sf indisponible ; cumul liquide non déterminable"}
    try:
        if snow is None:
            snow_markers=[]
            snow_info={"status":"indisponible","reason":"Champ de chutes de neige IFS sf absent"}
        else:
            snow_markers,snow_info=snow_off_mountain(x,y,snow)
    except Exception as exc:
        # Never assume an altitude from model T850 or from approximate polygons.
        snow_markers=[]
        snow_info={"status":"indisponible","reason":"Filtre altitude indisponible : "+str(exc)[:155]}
    risks["neige"]=snow_info
    cold_markers=[]
    if tmin is not None:
        cold_markers=peaks(x,y,-tmin,0,"gel",20)
        if cold_markers:
            low=min(p["value"] for p in cold_markers)
            risks["gel"]={"status":"marque" if low<=-5 else "possible",
                          "severity":"severe" if low<=-10 else "marque" if low<=-5 else "gel",
                          "min":round(low,2),"unit":"°C (Tmin 2 m/6 h)",
                          "reason":"Minimum sur les 6 h précédentes, points terrestres"}
        else:
            risks["gel"]={"status":"absent","reason":"Aucun point terrestre à 0 °C ou moins"}
    else:
        risks["gel"]={"status":"indisponible","reason":"Tmin 2 m indisponible : "+str(cold_error)}
    risks["inondation"]={"status":"indisponible",
                         "reason":"Crue non déductible d'un seul cumul de pluie de 6 h"}
    storm_markers=[]
    cape=f.get("_cape")
    if cape is not None and rain is not None:
        storm_bounds=FR_GEOGRAPHY if france else (-30,45,30,72)
        storm_region=region if france else ((y>=storm_bounds[2])&(y<=storm_bounds[3]))[:,None]&((x>=storm_bounds[0])&(x<=storm_bounds[1]))[None,:]
        signal=np.where(storm_region & (rain>=1),cape,np.nan)
        storm_markers=peaks(x,y,signal,500,"orage",10,bounds=storm_bounds)
        vmax=float(np.nanmax(signal)) if np.isfinite(signal).any() else 0.0
        risks["orage"]={"status":status(vmax,500,1500),"max":round(vmax,1),
                         "unit":"J/kg","reason":"Potentiel convectif IFS : CAPE à échéance et pluie ≥ 1 mm/6h ; pas une probabilité d'orage"}
    markers=(storm_markers+(peaks(x,y,wind,50,"vent_fort",20) if wind is not None else []) +
             (peaks(x,y,rain,10,"pluie_forte",20) if rain is not None else []) +
             snow_markers + cold_markers)
    # Adjacent pin collision is undesirable even across different phenomena.
    selected=[]
    # Priorité aux pictogrammes rouges, puis aux pics normalisés par phénomène.
    def priority(p):
        threshold=RED_MARKER_THRESHOLDS.get(p["kind"],1500.0)
        return (red_marker(p),(-p["value"] if p["kind"]=="gel" else p["value"])/threshold)
    # Europe : carte plus lisible, priorité aux signaux sévères et espacement accru.
    # France : conserver la densité et la sélection existantes.
    min_spacing_km=125 if france else 250
    for p in sorted(markers,key=lambda p:(red_marker(p),p["kind"]=="orage",priority(p)[1]),reverse=True):
        if all(distance_km(p["lon"],p["lat"],q["lon"],q["lat"])>=min_spacing_km for q in selected):
            selected.append(p)
            if not france and len(selected)>=10:
                break
    background=render(id,recorded,f,selected,risks,france=france)
    return {"id":id,"step_h":step,"model":model,"run_utc":recorded,
            "valid_utc":(run+timedelta(hours=step)).isoformat(),
            "background_path":str(background),"risks":risks,"markers":selected,
            "synoptic_consensus":f.get("_synoptic_consensus",{}),
            "t850_shading":{"enabled":True,"level_hpa":850,"unit":"°C",
                            "fixed_scale_c":[-20,20],"opacity":0.92,"palette":"kfs-spectrum-v1",
                            "description":"Température à 850 hPa modélisée, pas température au sol"},
            "risk_scope":"France métropolitaine et Corse" if france else "France et secteurs proches, domaine rectangulaire terre + mer",
            "zone":"france" if france else "europe",
            "method":"Rafales max 10 m, Tmin 2 m terrestre, pluie/neige sur les 6 h précédentes ; neige hors relief selon altitudes GLO-90 ; pas une vigilance officielle."}

def main():
    now=datetime.now(timezone.utc)
    atlas=json.loads((EU/"metadata.json").read_text(encoding="utf-8"))
    records=[];france_records=[]
    for id,step,model in STAGES:
        europe,france=calculate(id,step,model,atlas,now)
        records.append(europe);france_records.append(france)
    output={"schema_version":1,"generated_utc":now.isoformat(),
            "atlas_generated_utc":atlas["generated_utc"],
            "reference":"ECMWF Open Data, Copernicus DEM GLO-90 via Open-Meteo — champs géoréférencés",
            "stages":records,"france_stages":france_records}
    (OUT/"tendance-risques.json").write_text(json.dumps(output,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps({"generated_utc":output["generated_utc"],
                      "stages":[{"id":r["id"],"risks":{k:v["status"] for k,v in r["risks"].items()},
                                 "markers":len(r["markers"])} for r in records]},ensure_ascii=False))
if __name__=="__main__":main()
