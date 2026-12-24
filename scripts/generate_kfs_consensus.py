#!/usr/bin/env python3
"""KFS progressive synoptic blend with verified native valid times and atomic batch publication."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import argparse
import json
import math
import os
import subprocess
import sys
import zipfile
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import xarray as xr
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
from kfs_atlas_z500 import render_z500, STYLE_VERSION, NAVY, WHITE, EXTENT, atlas_field_canvas, atlas_field_finish
from kfs_premium_palettes import KFS_T850_CMAP, KFS_T850_NORM, KFS_T850_LEVELS
from check_france_cycles import noaa_index
from kfs_ecmwf_gate import ifs_plan, fresh_ifs_ready, STEPS, IFS_MAX

ROOT = Path("forecast-maps/europe")
MANIFEST = ROOT / "kfs-model-metadata.json"
FIELDS = ("msl", "gh", "t850")
STALE_IFS_FACTOR = .75  # provisional, pending cycle-specific verification
BASE_MODELS = ("ifs", "aifs-single", "gfs")
GRAPHCAST_MAX_SKILL_HOURS = 216
GRAPHCAST_MAX_NATIVE_HOURS = 240
GRAPHCAST_FETCH_TIMEOUT = 120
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


def _ecmwf_fields_from(source, model, run, temp, steps):
    client=Client(source=source,model=model,resol="0p25",maximum_retries=1,retry_after=5)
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

def ecmwf_fields(model, run, temp, steps=STEPS):
    errors=[]
    # Prefer the first public mirror with the exact cycle and lead; retrieval
    # still validates every field and falls back to the remaining mirrors.
    from publish_discord_runs import ecmwf_first_source, wmo_supported, wmo_ready, wmo_fields
    preferred=ecmwf_first_source(model,run,steps[0])
    # WMO Core is a native ECMWF IFS 0.5-degree product. Use only exact
    # verified fields and times; prefer 0.25-degree files when available.
    if model=="ifs" and not preferred and all(wmo_supported(run,s) for s in steps):
        try:
            if all(wmo_ready(run,s) for s in steps):
                result={}
                for step in steps:
                    result.update(wmo_fields(run,step,temp))
                return result
        except Exception as exc:
            print("KFS WMO fallback unavailable",run,steps,repr(exc)[:240],flush=True)
    sources=tuple(dict.fromkeys(([preferred] if preferred else [])+["ecmwf","aws","google","azure"]))
    for source in sources:
        try:
            result=_ecmwf_fields_from(source,model,run,temp,steps)
            print("ECMWF verified",model,source,tuple(steps),flush=True)
            return result
        except Exception as exc:
            errors.append(f"{source}: {exc!r}")
            print("ECMWF source unavailable",model,source,repr(exc)[:240],flush=True)
    raise RuntimeError(f"ECMWF {model} unavailable: " + "; ".join(errors))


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
        errors=[]
        # NOMADS may expose its index before the full GRIB is reachable.
        # Try each official NOAA distribution independently, including AWS.
        for source in ("nomads","aws","google","azure"):
            try:
                h=Herbie(run.replace(tzinfo=None),model="gfs",product="pgrb2.0p25",
                         fxx=step,priority=[source],verbose=False)
                if not h.grib or not h.idx:
                    raise FileNotFoundError(f"GFS GRIB/index not ready on {source}")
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
                print("GFS verified",step,source,flush=True)
                break
            except Exception as exc:
                errors.append(f"{source}: {exc!r}")
                print("GFS source unavailable",step,source,repr(exc)[:240],flush=True)
        else:
            raise RuntimeError(f"GFS +{step} unavailable: " + "; ".join(errors))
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


def graphcast_evidence(step, reports):
    """Select only top-two leads on three complete, common monthly samples."""
    if step not in STEPS or step > GRAPHCAST_MAX_SKILL_HOURS:
        return None
    models=(*BASE_MODELS,"graphcast")
    rows=[(r[0], e) for r in reports if (e:=paired_errors(r,step,models)) is not None][:3]
    if len(rows)!=3:
        return None
    mean={m:sum(e[m] for _,e in rows)/3 for m in models}
    rank=1+sum(mean[m]<mean["graphcast"] for m in BASE_MODELS)
    wins=sum(e["graphcast"]<sum(e[m] for m in BASE_MODELS)/3 for _,e in rows)
    if rank>2 or wins<2:
        return None
    return {"rank":rank,"months":[m for m,_ in rows],"mean_mae_hpa":mean,
            "months_beating_base_mean":wins,"cap":.25 if rank==1 else .18}


def graphcast_plan(run, steps, reports, manifest_path=None):
    """Use only the last independently published native file, at the exact valid time."""
    try:
        path=manifest_path or ROOT/"graphcast-metadata.json"
        doc=json.loads(path.read_text())
        source=utc(doc["run_utc"])
        delta=(run-source).total_seconds()/3600
        if source.hour not in (0,12) or delta not in (0,6,12) or doc["source_url"]!=graphcast_url(source):
            return None,{}
        plan={s:s+int(delta) for s in steps
              if graphcast_evidence(s,reports) and s+delta<=GRAPHCAST_MAX_NATIVE_HOURS}
        return source,plan
    except (OSError,ValueError,TypeError,KeyError):
        return None,{}


def graphcast_native_export(run, leads, target):
    """Isolate optional remote I/O; no incomplete series may enter the blend."""
    import fsspec
    import aiohttp
    fs=fsspec.filesystem("https",client_kwargs={"trust_env":True,
        "timeout":aiohttp.ClientTimeout(total=25,connect=6,sock_read=15)})
    for lead,grid in graphcast_fields(run,fs,leads).items():
        np.savez_compressed(target/f"graphcast-{lead:03}.npz",
            run_utc=run.isoformat(),valid_utc=(run+timedelta(hours=lead)).isoformat(),**grid)


def optional_graphcast(run,steps,reports,tmp):
    source,plan=graphcast_plan(run,steps,reports)
    if not plan:
        return {},None
    # The optional native model never blocks mandatory-model publication indefinitely.
    target=tmp/"graphcast"
    target.mkdir()
    cmd=[sys.executable,str(Path(__file__).resolve()),"--graphcast-native",
         source.isoformat(),str(target),",".join(map(str,plan.values()))]
    try:
        subprocess.run(cmd,check=True,timeout=GRAPHCAST_FETCH_TIMEOUT)
    except (OSError,subprocess.SubprocessError) as exc:
        print("GraphCast optional retrieval unavailable",repr(exc)[:240],flush=True)
    result={}
    for step,lead in plan.items():
        try:
            with np.load(target/f"graphcast-{lead:03}.npz",allow_pickle=False) as data:
                if utc(data["run_utc"].item())!=source or utc(data["valid_utc"].item())!=run+timedelta(hours=step):
                    continue
                grid={k:data[k] for k in FIELDS}
                if all(v.shape==(len(LAT),len(LON)) and np.isfinite(v).all() for v in grid.values()):
                    result[step]=grid
        except (OSError,ValueError,KeyError,EOFError,zipfile.BadZipFile):
            continue
    return result,source if result else None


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


def weights(step, active, ifs_age=0, intermediate=False, skill=None, audit=None, graphcast_age=0):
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
    evidence=graphcast_evidence(step,skill or []) if "graphcast" in active else None
    if "graphcast" in active and (not evidence or graphcast_age not in (0,6,12) or step+graphcast_age>GRAPHCAST_MAX_NATIVE_HOURS):
        raise ValueError("GraphCast lead, run age or skill not eligible")
    if ifs_age not in (0,6) or (ifs_age and ("ifs" not in active or not intermediate)):
        raise ValueError("Unexpected IFS age")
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
    if ifs_age:
        base["ifs"]*=STALE_IFS_FACTOR
    total=sum(base.values())
    result={k:v/total for k,v in base.items()}
    if skill is not None:
        result,meta=adaptive_weights(step,result,distance,ifs_age,skill)
        if audit is not None:
            audit.update(meta)
    if evidence:
        trial={m:v*.80 for m,v in result.items()}
        trial["graphcast"]=.20
        proposed,gmeta=adaptive_weights(step,trial,distance,ifs_age,skill)
        age_factor={0:1.,6:.75,12:.50}[graphcast_age]
        share=min(evidence["cap"],proposed["graphcast"])*age_factor
        result={**{m:v*(1.-share) for m,v in result.items()},"graphcast":share}
        if audit is not None:
            audit["graphcast"]={**evidence,"age_hours":graphcast_age,"age_factor":age_factor,
                 "proposed_weight":proposed["graphcast"],"effective_weight":share,
                 "method":gmeta["status"]}
    if abs(sum(result.values())-1.)>1e-8 or set(result)!=set(active) or min(result.values())<0:
        raise ValueError("Weight normalization failed")
    spread=max(distance(a,b) for a in active for b in active)
    return result,winner,spread


def render_temperature(values,run,step,source):
    fig,ax=atlas_field_canvas()
    tr=ccrs.PlateCarree()
    shade=ax.contourf(LON,LAT,values,levels=KFS_T850_LEVELS,cmap=KFS_T850_CMAP,norm=KFS_T850_NORM,extend="both",transform=tr)
    lines=ax.contour(LON,LAT,values,levels=np.arange(-40,41,5),colors="#18212a",linewidths=.6,transform=tr)
    ax.clabel(lines,fmt="%d",fontsize=8)
    return atlas_field_finish(fig,ax,shade,"KFS",run,step,"Température 850 hPa (°C)",source,ticks=np.arange(-30,31,10))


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


def generate(run,steps=STEPS,old=None):
    ROOT.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory() as td:
        tmp=Path(td)
        ifs,ifs_runs=ifs_fields(run,tmp,steps)
        inputs={"ifs":ifs,"aifs-single":ecmwf_fields("aifs-single",run,tmp,steps)}
        inputs["gfs"]=gfs_fields(run,steps)
        from publish_discord_runs import _WMO_USED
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
        graph,graph_run=optional_graphcast(run,steps,skill,tmp)
        if graph:
            inputs["graphcast"]=graph
        for step in steps:
            active={m:by_step[step] for m,by_step in inputs.items() if step in by_step}
            runs={m:(ifs_runs[step] if m=="ifs" else graph_run if m=="graphcast" else run) for m in active}
            age=int((run-runs["ifs"]).total_seconds()/3600) if "ifs" in runs else 0
            audit={}
            gc_age=int((run-graph_run).total_seconds()/3600) if "graphcast" in active else 0
            w,bonus,spread=weights(step,active,age,run.hour in (6,18),skill,audit,graphcast_age=gc_age)
            blend={k:sum(w[m]*g[k] for m,g in active.items()).astype(np.float32) for k in FIELDS}
            if not all(np.isfinite(v).all() for v in blend.values()):
                raise ValueError("Invalid consensus")
            wmo_used="ifs" in active and (ifs_runs[step],int((run+timedelta(hours=step)-ifs_runs[step]).total_seconds()/3600)) in _WMO_USED
            ifs_label=("IFS WMO 0.5°" if wmo_used else "IFS")+(" (-6h)" if age else "")
            source=(ifs_label+" / " if "ifs" in active else "")+"AIFS / GFS"+((" / GraphCast"+(f" (-{gc_age}h)" if gc_age else "")) if "graphcast" in active else "")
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
            details[str(step)]={"generated_utc":generated,"publication_status":"final","valid_utc":(run+timedelta(hours=step)).isoformat(),"weights":w,"bonus_model":bonus,
                                "normalized_spread":round(spread,3),"skill":audit,"runs_utc":{m:r.isoformat() for m,r in runs.items()},"ifs_age_hours":age if "ifs" in runs else None,"ifs_resolution_deg":(.5 if wmo_used else .25) if "ifs" in runs else None}
            archive[str(step)]=sample({**active,"kfs":blend})
            print("KFS verified",step,w,flush=True)
        assert len(list(stage.glob("*.png")))==2*len(steps)
        updated=sum(runs_by_step.get(str(s))==run.isoformat() for s in STEPS)
        finalized=sum(runs_by_step.get(str(s))==run.isoformat() and details.get(str(s),{}).get("publication_status","final")=="final" for s in STEPS)
        graph_steps=[s for s in STEPS if runs_by_step.get(str(s))==run.isoformat() and "graphcast" in details.get(str(s),{}).get("weights",{})]
        graph_sources={str(s):graphcast_url(utc(details[str(s)]["runs_utc"]["graphcast"])) for s in graph_steps}
        manifest={"schema":1,"model":"kfs","label":"KFS (expérimental)","generated_utc":datetime.now(timezone.utc).isoformat(),
                  "publication_mode":"progressive","updated_steps":updated,"finalized_steps":finalized,
                  "run_utc":run.isoformat(),"step_hours":24,"steps":list(STEPS),"maps":{"kfs":maps},
                  "runs_utc":{"kfs":runs_by_step},"details":details,"grids":grids,
                  "source":"Native IFS, AIFS, GFS"+(", GraphCast NOAA/CIRA (IFS initialization)" if graph_steps else ""),
                  "graphcast_source_url":next(iter(graph_sources.values()),None),"graphcast_sources_by_step":graph_sources,
                  "graphcast_max_hours":max(graph_steps,default=0),"calculation_models":list(BASE_MODELS)+(["graphcast"] if graph_steps else []),"style":STYLE_VERSION,"skill_method":SKILL_METHOD,"skill_months":[r[0] for r in skill[:3]],"method":"Pondération adaptative KFS sur scores appariés de gradients MSLP et convergence; poids historiques si données insuffisantes; IFS précédent coefficient 0,75, absent à J+15 des runs 06/18Z.",
                  "units":{"msl_hpa":"hPa","z500_dam":"dam","t850_c":"°C"}}
        # Each verified batch is published atomically; only complete cycles enter skill verification.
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



def redraw_saved_maps():
    """Refresh Z500 PNGs from verified saved grids, without changing forecasts."""
    if not MANIFEST.exists():
        print("No published KFS grids to redraw",flush=True)
        return
    old=json.loads(MANIFEST.read_text())
    if old.get("style")==STYLE_VERSION:
        print("KFS map style already current",flush=True)
        return
    grids=old.get("grids",{})
    maps=old.get("maps",{}).get("kfs",{})
    runs=old.get("runs_utc",{}).get("kfs",{})
    if not grids or set(grids)!=set(maps):
        raise ValueError("Incomplete saved grid manifest")
    with TemporaryDirectory(dir=ROOT) as td:
        stage=Path(td)
        for key,grid in grids.items():
            step=int(key)
            run=utc(runs[key])
            if grid!=f"forecast-maps/europe/kfs-h{step:03}-grid.npz":
                raise ValueError("Unexpected grid path")
            name=f"kfs-h{step:03}-z500_msl.png"
            if maps[key].get("z500_msl")!=f"forecast-maps/europe/{name}":
                raise ValueError("Unexpected map path")
            with np.load(grid,allow_pickle=False) as g:
                if utc(g["run_utc"].item())!=run or utc(g["valid_utc"].item())!=run+timedelta(hours=step):
                    raise ValueError(f"Incorrect saved grid time at +{step}")
                detail=old.get("details",{}).get(key,{})
                weights_used=detail.get("weights",{})
                if not weights_used:
                    raise ValueError(f"Missing source weights at +{step}")
                source=("IFS (-6h) / " if detail.get("ifs_age_hours") else "IFS / " if "ifs" in weights_used else "")+"AIFS / GFS"
                if "graphcast" in weights_used:
                    source+=" / GraphCast"
                fig=render_z500(g["lon"],g["lat"],g["z500_dam"],g["msl_hpa"],"KFS",run,step,source)
                try:fig.savefig(stage/name,facecolor=fig.get_facecolor())
                finally:plt.close(fig)
                temp_name=f"kfs-h{step:03}-t850.png"
                if maps[key].get("t850")!=f"forecast-maps/europe/{temp_name}":
                    raise ValueError("Unexpected temperature map path")
                if not (np.array_equal(g["lon"],LON) and np.array_equal(g["lat"],LAT)):
                    raise ValueError("Unexpected saved temperature grid")
                fig=render_temperature(g["t850_c"],run,step,source)
                try:fig.savefig(stage/temp_name,facecolor=fig.get_facecolor())
                finally:plt.close(fig)
        for p in stage.glob("*.png"):
            os.replace(p,ROOT/p.name)
    old["style"]=STYLE_VERSION
    old["style_updated_utc"]=datetime.now(timezone.utc).isoformat()
    MANIFEST.write_text(json.dumps(old,ensure_ascii=False,indent=2)+"\n")
    print("KFS saved maps redrawn",len(grids),STYLE_VERSION,flush=True)


def self_test():
    shape=(len(LAT),len(LON))
    fake={"msl":np.full(shape,1010.),"gh":np.full(shape,550.),"t850":np.full(shape,5.)}
    for step in STEPS:
        active={m:fake for m in BASE_MODELS}
        w,_,spread=weights(step,active)
        assert set(w)==set(BASE_MODELS) and abs(sum(w.values())-1)<1e-8 and spread==0 and min(w.values())>=0
    assert np.array_equal(regrid(LON,LAT,fake["msl"]),fake["msl"])
    try:weights(24,{**{m:fake for m in BASE_MODELS},"graphcast":fake})
    except ValueError:pass
    else:raise AssertionError("GraphCast without paired skill must not enter KFS")
    for hour in (0,6,12,18):
        run=datetime(2026,12,4,hour,tzinfo=timezone.utc)
        plan=ifs_plan(run)
        short=hour in (6,18)
        assert len(plan)==(14 if short else 15)
        for step,(r,lead) in plan.items():
            assert r+timedelta(hours=lead)==run+timedelta(hours=step)
            assert lead<=(90 if short and r==run else 360)
        for step in STEPS:
            active={m:fake for m in BASE_MODELS if m!="ifs" or step in plan}
            age=6 if step in plan and plan[step][0]!=run else 0
            w,_,spread=weights(step,active,age,short)
            assert set(w)==set(active) and abs(sum(w.values())-1)<1e-8 and min(w.values())>=0 and spread==0
            if age:
                fresh,_,_=weights(step,active,0,short)
                assert w["ifs"]<fresh["ifs"]
    r={"n":[32]*15,"index_mae_hpa":{"ifs":[1.]*15,"aifs":[2.]*15,"gfs":[4.]*15}}
    reports=[(m,{k:r for k in SKILL_REGIMES},{}) for m in ("2026-10","2026-09","2026-08")]
    active={m:fake for m in BASE_MODELS}
    audit={}
    w,_,_=weights(72,active,skill=reports,audit=audit)
    assert audit["status"]=="adaptive" and w["ifs"]>w["aifs-single"]>w["gfs"]
    w,_,_=weights(72,active,skill=reports[:2],audit=audit)
    assert audit["status"]=="fallback" and w==weights(72,active)[0]
    assert paired_errors(("bad",{k:{**r,"n":[31]*15} for k in SKILL_REGIMES},{}),72,BASE_MODELS) is None
    x={"n_by_model":{"graphcast":[32]*9+[0]*6},"index_mae_hpa":{"graphcast":[.5]*9+[None]*6}}
    gc_reports=[(m,b,{k:x for k in SKILL_REGIMES}) for m,b,_ in reports]
    gc_active={**active,"graphcast":fake}
    assert graphcast_evidence(120,gc_reports)["rank"]==1
    assert graphcast_evidence(240,gc_reports) is None
    assert graphcast_evidence(120,gc_reports[:2]) is None
    w,_,_=weights(120,gc_active,skill=gc_reports)
    assert 0<w["graphcast"]<=.25 and abs(sum(w.values())-1)<1e-8
    for lag,factor in ((6,.75),(12,.50)):
        stale,_,_=weights(120,gc_active,skill=gc_reports,graphcast_age=lag)
        assert abs(stale["graphcast"]-w["graphcast"]*factor)<1e-8
    x2={**x,"index_mae_hpa":{"graphcast":[1.5]*9+[None]*6}}
    second=[(m,b,{k:x2 for k in SKILL_REGIMES}) for m,b,_ in reports]
    assert graphcast_evidence(120,second)["rank"]==2
    assert weights(120,gc_active,skill=second)[0]["graphcast"]<=.18
    with TemporaryDirectory() as td:
        mf=Path(td)/"graphcast.json"
        cycle=datetime(2026,12,24,0,tzinfo=timezone.utc)
        mf.write_text(json.dumps({"run_utc":cycle.isoformat(),"source_url":graphcast_url(cycle)}))
        src,plan=graphcast_plan(cycle+timedelta(hours=6),[120,168,240],gc_reports,mf)
        assert src==cycle and plan=={120:126,168:174}
        assert graphcast_plan(cycle+timedelta(hours=18),[120],gc_reports,mf)==(None,{})
    # A gap at an earlier lead must not hide a ready later lead.
    run=datetime(2026,12,5,0,tzinfo=timezone.utc)
    def fake_probe(model,cycle,lead,hints):
        return not (model=="gfs" and lead==48)
    assert available_steps(run,[24,48,72],{},probe=fake_probe)==[24,72]
    real=load_skill(datetime.now(timezone.utc))
    print("Complete skill archive:",[v[0] for v in real],flush=True)
    print("KFS four-cycle and adaptive skill tests passed")


def published_source_hints():
    """Positive hints only: source cards certify fields at their own cycle/lead.
    Never read pixels or substitute these hints for exact GRIB validation.
    A later lead in the same cycle is a reason to try earlier missing leads.
    """
    hints={}
    for filename,models in (("metadata.json",("ifs","aifs-single")),
                            ("noaa-metadata.json",("gfs",))):
        try:
            d=json.loads((ROOT/filename).read_text())
        except (OSError,ValueError):
            continue
        for model in models:
            for lead,value in d.get("runs_utc",{}).get(model,{}).items():
                record=d.get("maps",{}).get(model,{}).get(lead,{})
                if not {"z500_msl","t850"}<=set(record):
                    continue
                try:
                    key=(model,utc(value))
                    hints[key]=max(hints.get(key,0),int(lead))
                except (ValueError,TypeError):
                    continue
    return hints


def native_ready(model,run,lead,hints):
    """Fast positive detection. Retrieval always checks exact cycle and lead."""
    if hints.get((model,run),-1)>=lead:
        return True
    if model=="gfs":
        if noaa_index("gfs",run,lead):
            return True
        return bool(Herbie(run.replace(tzinfo=None),model="gfs",product="pgrb2.0p25",
                           fxx=lead,verbose=False).grib)
    # Check the exact native GRIB and index on the four public mirrors in
    # parallel. Do not depend on another model's map publishing workflow.
    from kfs_ecmwf_gate import native_ecmwf_ready
    return native_ecmwf_ready(model,run,lead)


def available_steps(run,needed,hints,probe=native_ready):
    plan=ifs_plan(run)
    def check(step):
        sources=[("aifs-single",run,step),("gfs",run,step)]
        if step in plan:
            source,lead=plan[step]
            sources.append(("ifs",source,lead))
        missing=[]
        for model,cycle,lead in sources:
            try:
                if not probe(model,cycle,lead,hints):
                    missing.append(model)
            except Exception as exc:
                missing.append(model)
                print("KFS probe error",model,cycle,lead,str(exc)[:180],flush=True)
        return step,missing
    with ThreadPoolExecutor(max_workers=5) as pool:
        results=list(pool.map(check,needed))
    print("KFS readiness",run.isoformat(),
          {str(step):missing or "ready" for step,missing in results},flush=True)
    return [step for step,missing in results if not missing]


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--self-test",action="store_true")
    parser.add_argument("--redraw-only",action="store_true")
    parser.add_argument("--graphcast-native",nargs=3,metavar=("RUN","DIR","LEADS"))
    args=parser.parse_args()
    if args.graphcast_native:
        r,target,leads=args.graphcast_native
        graphcast_native_export(utc(r),tuple(map(int,leads.split(","))),Path(target))
        return
    if args.redraw_only:
        redraw_saved_maps()
        return
    if args.self_test:
        self_test()
        return
    now=datetime.now(timezone.utc)
    cycle=now.replace(hour=now.hour//6*6,minute=0,second=0,microsecond=0)
    old=json.loads(MANIFEST.read_text()) if MANIFEST.exists() else {}
    previous=utc(old["run_utc"]) if old.get("run_utc") else datetime(1970,1,1,tzinfo=timezone.utc)
    hints=published_source_hints()
    candidates=[r for r in (cycle,cycle-timedelta(hours=6),cycle-timedelta(hours=12)) if r>=previous]
    # Prefer the newest genuinely available cycle. Older or partially
    # published cycles are retried only when no newer cycle can be calculated.
    for run in candidates:
        runs=old.get("runs_utc",{}).get("kfs",{})
        details=old.get("details",{})
        needed=[]
        for step in STEPS:
            k=str(step)
            current=run==previous and runs.get(k,old.get("run_utc"))==run.isoformat() and k in details
            if not current or details[k].get("publication_status")=="provisional":
                needed.append(step)
        if not needed:
            continue
        if run > previous and not fresh_ifs_ready(run):
            print("KFS awaiting fresh native IFS", run.isoformat(), flush=True)
            continue
        # For a new cycle, try the first three leads before probing every
        # long-range field. If none is ready, still check the later leads.
        if run>previous and len(needed)>3:
            steps=available_steps(run,needed[:3],hints)
            if not steps:
                steps=available_steps(run,needed[3:],hints)
        else:
            steps=available_steps(run,needed,hints)
        if not steps:
            # Do not download GRIB speculatively while source availability is unconfirmed.
            continue
        # Release the first few leads promptly. Bound recovery batches too,
        # so a missing late lead cannot stall a large all-or-nothing download.
        steps=steps[:3] if run>previous else steps[:6]
        # If a group fails, split it and try independent leads rather than
        # treating an unavailable early lead as evidence against every later one.
        pending=[tuple(steps)]
        attempts=0
        while pending and attempts<8:
            batch=pending.pop(0)
            attempts+=1
            try:
                generate(run,batch,old)
                return
            except Exception as exc:
                print("KFS native retrieval not ready",run,batch,repr(exc)[:500],flush=True)
                if len(batch)>1:
                    mid=max(1,len(batch)//2)
                    pending[0:0]=[batch[:mid],batch[mid:]]
    print("No newer calculable KFS step; previous maps preserved",flush=True)


if __name__=="__main__":
    main()
