#!/usr/bin/env python3
"""KFS progressive synoptic blend with verified native valid times and atomic batch publication."""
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
IFS_SHORT_MAX = 90
IFS_MAX = 360
STALE_IFS_FACTOR = .75  # provisional, pending cycle-specific verification
GRAPHCAST_GRACE_HOURS = 8
BASE_MODELS = ("ifs", "aifs-single", "gfs")
SKILL_ROOT = Path("data/model-skill")
SKILL_IDS = {"ifs":"ifs","aifs-single":"aifs","gfs":"gfs","graphcast":"graphcast"}
SKILL_REGIMES = ("blocage_atlantique","anticyclone_scandinave","flux_zonal")
SKILL_METHOD = "50% trois mois complets / 30% dernier mois complet / 20% convergence actuelle; MAE gradients de pression appariés; expérimental"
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


def ecmwf_fields(model, run, temp, steps=STEPS):
    client=Client(source="ecmwf",model=model,resol="0p25",maximum_retries=2,retry_after=5)
    result={step:{} for step in steps}
    for name,param,var,level in (("msl","msl","msl",None),("gh","gh","gh",500),("t850","t","t",850)):
        path=temp/f"{model}-{name}.grib2"
        opt={"levelist":level} if level else {}
        try:
            client.retrieve(date=run.strftime("%Y-%m-%d"),time=run.hour,stream="oper",type="fc",
                            step=list(steps),param=param,target=str(path),**opt)
            with xr.open_dataset(path,engine="cfgrib",backend_kwargs={"indexpath":""}) as ds:
                a=ds[var]
                if "step" not in a.dims:
                    if len(steps)!=1 or "step" not in a.coords:
                        raise ValueError("Missing daily steps")
                    a=a.expand_dims("step")
                leads=np.asarray(a.step.values).astype("timedelta64[h]").astype(int)
                if set(leads)!=set(steps) or len(leads)!=len(steps):
                    raise ValueError("Incomplete ECMWF run")
                for step in steps:
                    row=a.isel(step=int(np.flatnonzero(leads==step)[0]))
                    result[step][name]=grib_array(row,name,run,step)
        finally:
            path.unlink(missing_ok=True)
    return result


def ifs_plan(run):
    """Map each KFS lead to the exact native IFS cycle and lead; never extrapolate."""
    short=run.hour in (6,18)
    return {s:(run,s) if not short or s<=IFS_SHORT_MAX else
              (run-timedelta(hours=6),s+6)
            for s in STEPS if not short or s<=IFS_SHORT_MAX or s+6<=IFS_MAX}


def ifs_fields(run,temp,steps=STEPS):
    plan={s:v for s,v in ifs_plan(run).items() if s in steps}
    result={}
    for source in sorted({r for r,_ in plan.values()}):
        leads=tuple(lead for r,lead in plan.values() if r==source)
        fields=ecmwf_fields("ifs",source,temp,leads)
        for step,(r,lead) in plan.items():
            if r==source:
                assert r+timedelta(hours=lead)==run+timedelta(hours=step)
                result[step]=fields[lead]
    return result,{s:r for s,(r,_) in plan.items()}


def gfs_fields(run,steps=STEPS):
    result={}
    for step in steps:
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


def graphcast_fields(run,fs,steps=STEPS):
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
            for step in (s for s in steps if s<=240):
                def get(names,lev=None):
                    return field(ds,names,lat,lon,time,step,iy,ix,lev)
                result[step]={
                    "msl":regrid(x[ix],y[iy],pressure(*get(("mslp","msl","prmsl","mean_sea_level_pressure","pressure_msl")))),
                    "gh":regrid(x[ix],y[iy],height(*get(("z500","geopotential_500","geopotential_500hPa","gh500","z","geopotential","geopotential_height","gh"),500))),
                    "t850":regrid(x[ix],y[iy],temperature(*get(("t850","temperature_850","temperature_850hPa","t","temperature","air_temperature","tmp"),850))),
                }
                print("GraphCast verified",step,flush=True)
    return result


def load_skill(run, root=SKILL_ROOT):
    """Only completed, recent and fully sampled months. Never use future verifying dates."""
    reports=[]
    for path in sorted(root.glob("????-??-regimes.json"),reverse=True):
        try:
            d=json.loads(path.read_text())
            month=d["period"]
            start=datetime.fromisoformat(month+"-01").replace(tzinfo=timezone.utc)
            age_months=(run.year-start.year)*12+run.month-start.month
            if not 1<=age_months<=6:
                continue
            dates=[f"{month}-{day:02d}" for day in (1,5,9,13,17,21,25,29)]
            if d["run_dates"]!=dates or datetime.fromisoformat(dates[-1]).replace(tzinfo=timezone.utc)+timedelta(days=16)>run:
                continue
            coverage=d.get("coverage",{})
            if coverage and (coverage.get("status")!="complete" or coverage.get("verified_run_count")!=8 or coverage.get("expected_run_count")!=8):
                continue
            if not {"ifs","aifs","gfs"}<=set(d["models"]):
                continue
            extra={}
            try:
                x=json.loads(path.with_name(month+"-regimes-ai.json").read_text())
                if (x["period"]==month and x["run_dates"]==dates
                    and x["baseline_generated_utc"]==d["generated_utc"]
                    and x["models"].get("graphcast")==CODE):
                    extra=x["regimes"]
            except (OSError,ValueError,KeyError,TypeError):
                pass
            reports.append((month,d["regimes"],extra))
        except (OSError,ValueError,KeyError,TypeError):
            continue
    return reports


def paired_errors(report,step,models):
    """All selected models must have the same complete 8 x 4 verifying hours."""
    month,base,extra=report
    i=step//24-1
    errors={m:[] for m in models}
    try:
        for regime in SKILL_REGIMES:
            r=base[regime]
            n=r["n"][i]
            if n!=32:
                return None
            for m in models:
                name=SKILL_IDS[m]
                src=extra[regime] if m=="graphcast" else r
                ns=src.get("n_by_model",{}).get(name)
                if (m=="graphcast" and ns is None) or (ns is not None and ns[i]!=n):
                    return None
                v=src["index_mae_hpa"][name][i]
                if v is None or not math.isfinite(v) or v<0:
                    return None
                errors[m].append(float(v))
    except (KeyError,IndexError,TypeError,ValueError):
        return None
    return {m:sum(a)/len(a) for m,a in errors.items()}


def normalize(values):
    total=sum(values.values())
    if not math.isfinite(total) or total<=0:
        raise ValueError("Invalid skill weights")
    return {m:v/total for m,v in values.items()}


def adaptive_weights(step, prior, distance, ifs_age, reports):
    models=list(prior)
    def matched(ms):
        return [(r[0],e) for r in reports if (e:=paired_errors(r,step,ms)) is not None][:3]
    rows=matched(models)
    reserved={}
    # Do not rank GraphCast on a different sample; preserve its prior share if unmatched.
    if "graphcast" in models and len(rows)<3:
        reserved={"graphcast":prior["graphcast"]}
        models=[m for m in models if m!="graphcast"]
        rows=matched(models)
    if len(rows)<3:
        return prior,{"status":"fallback","reason":"moins de trois mois complets appariés","months":[m for m,_ in rows]}
    def score(errors):
        # Temper inverse error to limit sensitivity to an eight-run sample.
        return normalize({m:1./math.sqrt(max(.1,errors[m])) for m in models})
    monthly=[score(e) for _,e in rows]
    rolling={m:sum(a[m] for a in monthly)/3 for m in models}
    latest=monthly[0]
    consensus=normalize({m:1./(1.+sum(distance(m,b) for b in models if b!=m)/max(1,len(models)-1)) for m in models})
    combined={m:.50*rolling[m]+.30*latest[m]+.20*consensus[m] for m in models}
    if ifs_age and "ifs" in combined:
        combined["ifs"]*=STALE_IFS_FACTOR
    adjusted=normalize(combined)
    result={**{m:v*(1.-sum(reserved.values())) for m,v in adjusted.items()},**reserved}
    return result,{"status":"adaptive","months":[m for m,_ in rows],"metric":"MAE des trois gradients MSLP, hPa",
                   "models":models,"fixed_weights":reserved,"monthly_mae":{m:e for m,e in rows},
                   "rolling_component":rolling,"latest_component":latest,"convergence_component":consensus}


def weights(step, active, ifs_age=0, intermediate=False, skill=None, audit=None, provisional=False):
    # Same base anchors and synoptic agreement bonus as the 15-day tendency.
    # Intermediate steps use linear weights, NOT interpolated meteorological fields.
    knots=[3,7,10,15]
    base={k:float(np.interp(step/24,knots,v)) for k,v in zip(BASE_MODELS,
        ([.50,.40,.40,.20],[.30,.40,.20,.30],[.20,.20,.30,.40]))}
    required=set(BASE_MODELS)
    if intermediate and step+6>IFS_MAX:
        required.remove("ifs")
    if not required.issubset(active) or set(active)-required-{"graphcast"}:
        raise ValueError("Required model missing or unexpected model")
    if ifs_age not in (0,6) or (ifs_age and ("ifs" not in active or not intermediate)):
        raise ValueError("Unexpected IFS age")
    if ("graphcast" in active and step>240) or (not intermediate and not provisional and step<=240 and "graphcast" not in active):
        raise ValueError("Invalid GraphCast coverage")
    base={m:v for m,v in base.items() if m in required}
    area=np.broadcast_to(np.cos(np.radians(LAT))[:,None],(len(LAT),len(LON)))
    def distance(a,b):
        return math.sqrt(sum(float(np.average(((active[a][k]-active[b][k])/SCALES[k])**2,weights=area)) for k in FIELDS)/3)
    # Preserve the original synoptic bonus; redistribute missing IFS only by normalization.
    bonus=max(0.,1.-sum(float(np.interp(step/24,knots,v)) for v in ([.50,.40,.40,.20],[.30,.40,.20,.30],[.20,.20,.30,.40])))
    winner=None
    if bonus>1e-8:
        winner=min(base,key=lambda a:(sum(base[b]*distance(a,b) for b in base),-base[a]))
        base[winner]+=bonus
    # Provisional 20% GraphCast share, tapered before its verified +240h limit.
    gc=.20 if step<=192 else .15 if step==216 else .10 if step==240 else 0.
    if "graphcast" not in active:
        gc=0.
    if ifs_age:
        base["ifs"]*=STALE_IFS_FACTOR
    total=sum(base.values())
    result={k:v/total*(1.-gc) for k,v in base.items()}
    if gc:result["graphcast"]=gc
    if skill is not None:
        result,meta=adaptive_weights(step,result,distance,ifs_age,skill)
        if audit is not None:
            audit.update(meta)
    if abs(sum(result.values())-1.)>1e-8 or set(result)!=set(active) or min(result.values())<0:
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
    fig.text(.653,.958,"KFS",fontsize=12,color=WHITE,fontweight="bold")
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


def generate(run,fs,use_graphcast=True,steps=STEPS,old=None,short_final=False):
    ROOT.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory() as td:
        tmp=Path(td)
        ifs,ifs_runs=ifs_fields(run,tmp,steps)
        inputs={"ifs":ifs,"aifs-single":ecmwf_fields("aifs-single",run,tmp,steps)}
        inputs["gfs"]=gfs_fields(run,steps)
        if use_graphcast and any(s<=240 for s in steps):
            inputs["graphcast"]=graphcast_fields(run,fs,steps)
        stage=tmp/"publish"
        stage.mkdir()
        old=old or {}
        maps=dict(old.get("maps",{}).get("kfs",{}))
        details={k:dict(v) for k,v in old.get("details",{}).items()}
        grids=dict(old.get("grids",{}))
        runs_by_step=dict(old.get("runs_utc",{}).get("kfs",{}))
        for k,d in details.items():
            d.setdefault("generated_utc",old.get("generated_utc"))
            runs_by_step.setdefault(k,old.get("run_utc"))
        aroot=Path("data/kfs-model-verification")
        aroot.mkdir(parents=True,exist_ok=True)
        partial=aroot/f"{run:%Y%m%d%H}.partial"
        final_path=aroot/f"{run:%Y%m%d%H}.json"
        archive={}
        for saved in (partial,final_path):
            if saved.exists():
                prior=json.loads(saved.read_text())
                if prior.get("run_utc")==run.isoformat():
                    archive=prior.get("samples",{})
                    break
        generated=datetime.now(timezone.utc).isoformat()
        skill=load_skill(run)
        print("KFS skill months", [r[0] for r in skill],flush=True)
        for step in steps:
            active={m:by_step[step] for m,by_step in inputs.items() if step in by_step}
            runs={m:(ifs_runs[step] if m=="ifs" else run) for m in active}
            age=int((run-runs["ifs"]).total_seconds()/3600) if "ifs" in runs else 0
            audit={}
            provisional=step<=240 and "graphcast" not in active and not short_final
            w,bonus,spread=weights(step,active,age,run.hour in (6,18),skill,audit,provisional=provisional)
            blend={k:sum(w[m]*g[k] for m,g in active.items()).astype(np.float32) for k in FIELDS}
            if not all(np.isfinite(v).all() for v in blend.values()):
                raise ValueError("Invalid consensus")
            source=("IFS (-6h) / " if age else "IFS / " if "ifs" in active else "")+"AIFS / GFS"+(" / GraphCast" if "graphcast" in active else "")
            names={}
            for kind,fig in (("z500_msl",render_z500(LON,LAT,blend["gh"],blend["msl"],"KFS",run,step,source)),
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
            runs_by_step[str(step)]=run.isoformat()
            details[str(step)]={"generated_utc":generated,"publication_status":"provisional" if provisional else "final","valid_utc":(run+timedelta(hours=step)).isoformat(),"weights":w,"bonus_model":bonus,
                                "normalized_spread":round(spread,3),"skill":audit,"runs_utc":{m:r.isoformat() for m,r in runs.items()},"ifs_age_hours":age if "ifs" in runs else None}
            archive[str(step)]=sample({**active,"kfs":blend})
            print("KFS verified",step,w,flush=True)
        assert len(list(stage.glob("*.png")))==2*len(steps)
        updated=sum(runs_by_step.get(str(s))==run.isoformat() for s in STEPS)
        finalized=sum(runs_by_step.get(str(s))==run.isoformat() and details.get(str(s),{}).get("publication_status","final")=="final" for s in STEPS)
        manifest={"schema":1,"model":"kfs","label":"KFS (expérimental)","generated_utc":datetime.now(timezone.utc).isoformat(),
                  "publication_mode":"progressive","updated_steps":updated,"finalized_steps":finalized,
                  "run_utc":run.isoformat(),"step_hours":24,"steps":list(STEPS),"maps":{"kfs":maps},
                  "runs_utc":{"kfs":runs_by_step},"details":details,"grids":grids,
                  "source":"Native IFS, AIFS, GFS, GraphCast NOAA/CIRA (IFS initialization)","graphcast_source_url":graphcast_url(run) if use_graphcast else None,
                  "graphcast_max_hours":240 if use_graphcast else 0,"style":STYLE_VERSION,"skill_method":SKILL_METHOD,"skill_months":[r[0] for r in skill[:3]],"method":"Pondération adaptative KFS sur scores appariés de gradients MSLP et convergence; poids historiques si données insuffisantes; IFS précédent coefficient 0,75, absent à J+15 des runs 06/18Z.",
                  "units":{"msl_hpa":"hPa","z500_dam":"dam","t850_c":"°C"}}
        # Only a complete cycle enters the repository. Git commit publishes all files together.
        for path in stage.iterdir():
            os.replace(path,ROOT/path.name) if path.stat().st_dev==ROOT.stat().st_dev else __import__("shutil").move(str(path),str(ROOT/path.name))
        current_details={str(s):details[str(s)] for s in STEPS if runs_by_step.get(str(s))==run.isoformat()}
        record={"schema":1,"run_utc":run.isoformat(),"details":current_details,"samples":archive}
        if finalized==len(STEPS) and set(archive)=={str(s) for s in STEPS}:
            final_path.write_text(json.dumps(record,ensure_ascii=False,separators=(",",":"))+"\n")
            partial.unlink(missing_ok=True)
        else:
            partial.write_text(json.dumps(record,ensure_ascii=False,separators=(",",":"))+"\n")
        # Abandoned incomplete cycles must never enter the verification dataset.
        for saved in aroot.glob("*.partial"):
            if saved!=partial and saved.stem<run.strftime("%Y%m%d%H"):
                saved.unlink(missing_ok=True)
        MANIFEST.write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+"\n")
    print("KFS progressive cycle",run,updated,"updated",finalized,"finalized",flush=True)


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
    provisional_weights,_,_=weights(24,{m:fake for m in BASE_MODELS},provisional=True)
    assert set(provisional_weights)==set(BASE_MODELS) and abs(sum(provisional_weights.values())-1)<1e-8
    try:weights(24,{m:fake for m in BASE_MODELS})
    except ValueError:pass
    else:raise AssertionError("Missing GraphCast accepted")
    for hour in (0,6,12,18):
        run=datetime(2026,12,4,hour,tzinfo=timezone.utc)
        plan=ifs_plan(run)
        short=hour in (6,18)
        assert len(plan)==(14 if short else 15)
        for step,(r,lead) in plan.items():
            assert r+timedelta(hours=lead)==run+timedelta(hours=step)
            assert lead<=(90 if short and r==run else 360)
        if short:
            for gc_available in (False,True):
                for step in STEPS:
                    active={m:fake for m in BASE_MODELS if m!="ifs" or step in plan}
                    if gc_available and step<=240:active["graphcast"]=fake
                    age=6 if step in plan and plan[step][0]!=run else 0
                    w,_,spread=weights(step,active,age,True)
                    assert set(w)==set(active) and abs(sum(w.values())-1)<1e-8 and min(w.values())>=0 and spread==0
                    if age:
                        fresh,_,_=weights(step,active,0,True)
                        assert w["ifs"]<fresh["ifs"]
    # Synthetic paired archive: best model receives more weight, missing GraphCast
    # retains its prior share; no partial month or mismatched count is accepted.
    r={"n":[32]*15,"index_mae_hpa":{"ifs":[1.]*15,"aifs":[2.]*15,"gfs":[4.]*15}}
    x={"n_by_model":{"graphcast":[32]*9+[0]*6},"index_mae_hpa":{"graphcast":[.5]*9+[None]*6}}
    reports=[(m,{k:r for k in SKILL_REGIMES},{k:x for k in SKILL_REGIMES}) for m in ("2026-10","2026-09","2026-08")]
    active={m:fake for m in (*BASE_MODELS,"graphcast")}
    audit={}
    w,_,_=weights(72,active,skill=reports,audit=audit)
    assert audit["status"]=="adaptive" and w["graphcast"]>w["ifs"]>w["aifs-single"]>w["gfs"]
    w,_,_=weights(240,active,skill=reports,audit=audit)
    assert abs(w["graphcast"]-.10)<1e-8 and audit["fixed_weights"]=={"graphcast":.10}
    w,_,_=weights(72,active,skill=reports[:2],audit=audit)
    assert audit["status"]=="fallback"
    assert w==weights(72,active)[0]
    assert paired_errors(("bad",{k:{**r,"n":[31]*15} for k in SKILL_REGIMES},{}),72,BASE_MODELS) is None
    real=load_skill(datetime.now(timezone.utc))
    print("Complete skill archive:",[v[0] for v in real],flush=True)
    print("KFS four-cycle and adaptive skill tests passed")


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--self-test",action="store_true")
    args=parser.parse_args()
    if args.self_test:
        self_test()
        return
    now=datetime.now(timezone.utc)
    cycle=now.replace(hour=now.hour//6*6,minute=0,second=0,microsecond=0)
    old=json.loads(MANIFEST.read_text()) if MANIFEST.exists() else {}
    previous=utc(old["run_utc"]) if old.get("run_utc") else datetime(1970,1,1,tzinfo=timezone.utc)
    fs=fsspec.filesystem("https",client_kwargs={"trust_env":True})
    for run in (cycle,cycle-timedelta(hours=6),cycle-timedelta(hours=12)):
        if run<previous:
            break
        short=run.hour in (6,18)
        try:
            use_graphcast=fs.exists(graphcast_url(run))
        except Exception as exc:
            print("GraphCast availability probe:",exc,flush=True)
            use_graphcast=False
        short_final=short and now-run>=timedelta(hours=GRAPHCAST_GRACE_HOURS)
        runs=old.get("runs_utc",{}).get("kfs",{})
        details=old.get("details",{})
        needed=[]
        for step in STEPS:
            k=str(step)
            current=run==previous and runs.get(k,old.get("run_utc"))==run.isoformat() and k in details
            if not current:
                needed.append(step)
            elif step<=240 and "graphcast" not in details[k].get("weights",{}) and (use_graphcast or (short_final and details[k].get("publication_status")=="provisional")):
                needed.append(step)
        if not needed:
            continue
        def ready(step):
            if utc(ecmwf_latest("aifs-single",step))<run:
                return False
            plan=ifs_plan(run)
            if step in plan:
                source,lead=plan[step]
                if utc(ecmwf_latest("ifs",lead))<source:
                    return False
            return bool(Herbie(run.replace(tzinfo=None),model="gfs",product="pgrb2.0p25",fxx=step,verbose=False).grib)
        # Native forecast files arrive approximately in lead order. Binary
        # search the available prefix, then verify every actual field on read.
        lo,hi=0,len(needed)
        while lo<hi:
            mid=(lo+hi)//2
            try:
                available=ready(needed[mid])
            except Exception as exc:
                print("Input availability probe:",run,needed[mid],exc,flush=True)
                available=False
            if available:
                lo=mid+1
            else:
                hi=mid
        steps=tuple(needed[:lo])
        if not steps:
            continue
        # A late/missing field must not prevent publishing a smaller prefix.
        while steps:
            try:
                generate(run,fs,use_graphcast,steps,old,short_final)
                return
            except Exception as exc:
                print("Progressive batch not yet ready",run,steps,exc,flush=True)
                if len(steps)==1:
                    break
                steps=steps[:max(1,len(steps)//2)]
    print("No newer calculable KFS step; previous maps preserved",flush=True)


if __name__=="__main__":
    main()
