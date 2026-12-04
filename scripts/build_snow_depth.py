#!/usr/bin/env python3
"""KFS snow depth: native ICON-EU, optional ICON-D2, hourly model depth.
Quarter-hour linear interpolation of the model state, not radar assimilation.
"""
import datetime as dt
import json
import re
from pathlib import Path
from tempfile import TemporaryFile
from concurrent.futures import ThreadPoolExecutor
import numpy as np
from PIL import Image
from scipy.spatial import cKDTree
from eccodes import codes_grib_new_from_file,codes_get_array,codes_set,codes_release
from generate_hourly_precip_phase import payload, available, key, hours, grid_identity
from urllib.parse import quote
UTC=dt.timezone.utc
W,H=730,735
BOUNDS=(-5.8,51.6-735/65,-5.8+730/46,51.6)
X,Y=np.meshgrid(-5.8+(np.arange(W)+.5)/46,51.6-(np.arange(H)+.5)/65)
XY=np.column_stack((X.ravel()*.68,Y.ravel()))
LEVELS=np.array([.2,1,2,5,10,20,50,100])
COLORS=["#e2f5ff","#a8ddff","#60b7f5","#3877db","#6450ba","#a23da1","#e64794","#f9a2c9"]
def url(model,run,field,h):
    cycle=quote(run.strftime("%Y-%m-%dT%H:00"),safe="")
    return f"https://opendata.dwd.de/weather/nwp/v1/m/{model}/p/{field}/r/{cycle}/s/PT{h:03d}H00M.grib2"
def read(model,run,field,h):
    with TemporaryFile() as f:
        f.write(payload(url(model,run,field,h)));f.seek(0)
        g=codes_grib_new_from_file(f)
        if g is None:raise ValueError("Invalid GRIB "+field)
        try:
            codes_set(g,"missingValue",1e30)
            vals=np.asarray(codes_get_array(g,"values"))
            meta=grid_identity(g);units=str(key(g,"units","")).lower().strip()
            if field=="H_SNOW":
                valid=run+dt.timedelta(hours=h)
                if key(g,"dataDate")!=int(run.strftime("%Y%m%d")) or key(g,"dataTime")!=run.hour*100 or key(g,"validityDate")!=int(valid.strftime("%Y%m%d")) or key(g,"validityTime")!=valid.hour*100 or key(g,"stepType")!="instant" or hours(key(g,"endStep"))!=h or units!="m":raise ValueError("Snow depth metadata mismatch")
                if tuple(key(g,k) for k in ("discipline","parameterCategory","parameterNumber"))!=(0,1,11):raise ValueError("Unexpected GRIB parameter")
                vals=np.where(np.isfinite(vals)&(vals>=0)&(vals<=30),100*vals,np.nan)
            elif field in ("CLAT","CLON"):
                if units in ("rad","radian","radians"):vals=np.degrees(vals)
                elif not (units.startswith("degree") or units=="deg"):raise ValueError("Coordinate units")
                if not np.isfinite(vals).all() or np.max(np.abs(vals))>360:raise ValueError("Invalid coordinates")
            return vals,meta
        finally:codes_release(g)
def model_frames(model,start,end):
    now=dt.datetime.now(UTC)
    anchor=now.replace(hour=now.hour//3*3,minute=0,second=0,microsecond=0)
    for lag in range(1,6):
        run=anchor-dt.timedelta(hours=3*lag)
        h0=int((start-run).total_seconds()/3600);h1=int((end-run).total_seconds()/3600)
        if h0<0 or h1>(48 if model=="icon-d2" else 78):continue
        if not all(available(url(model,run,f,h)) for f,h in [("CLAT",0),("CLON",0),("H_SNOW",h0),("H_SNOW",h1)]):continue
        try:
            with ThreadPoolExecutor(max_workers=3) as pool:
                lat,lon=pool.map(lambda f:read(model,run,f,0),["CLAT","CLON"])
                if lat[1]!=lon[1] or not lat[1][2]:raise ValueError("Native grid UUID missing")
                yy,xx=lat[0],(lon[0]+180)%360-180
                if len(xx)!=len(yy):raise ValueError("Coordinate length mismatch")
                w,s,e,n=BOUNDS
                mask=(xx>=w-.15)&(xx<=e+.15)&(yy>=s-.15)&(yy<=n+.15)
                if mask.sum()<10000:raise ValueError("Too few French grid points")
                dist,idx=cKDTree(np.column_stack((xx[mask]*.68,yy[mask]))).query(XY,workers=2)
                covered=dist<(.035 if model=="icon-d2" else .085)
                rows=[]
                for vals,meta in pool.map(lambda h:read(model,run,"H_SNOW",h),range(h0,h1+1)):
                    if meta!=lat[1] or len(vals)!=len(mask):raise ValueError("Snow depth grid differs")
                    out=vals[mask][idx];out[~covered]=np.nan
                    rows.append(out.reshape(H,W).astype("float32"))
            return run,rows
        except Exception as e:
            print(model,run.isoformat(),str(e)[:220],flush=True)
    raise RuntimeError("No complete recent "+model+" depth cycle")
def interpolate(a,b,f):
    if f==0:return a
    if f==1:return b
    return a*(1-f)+b*f
def classify(v):
    idx=np.zeros(v.shape,dtype=np.uint8)
    good=np.isfinite(v)
    idx[~good]=len(COLORS)+1
    snow=good&(v>=LEVELS[0])
    idx[snow]=np.searchsorted(LEVELS,v[snow],side="right")
    return idx
def render(v,path):
    idx=classify(v)
    im=Image.fromarray(idx,mode="P")
    palette=[0,0,0]+[int(c[i:i+2],16) for c in COLORS for i in (1,3,5)]+[125,145,160]
    im.putpalette(palette+[0]*(768-len(palette)))
    im.save(path,transparency=bytes([0]+[230]*len(COLORS)+[150]),optimize=True)
def observed_anchor(start):
    """Use only the latest sufficiently recent, georeferenced IMS analysis.
    A categorical mask gives no measured snow depth. Missing/old observations
    never imply zero snow. Reduce the correction with observation age."""
    root=Path("data/snow-cover")
    try:
        m=json.loads((root/"latest.json").read_text())
        stamp=dt.datetime.fromisoformat(m["date"])
        age=(start-stamp).total_seconds()/3600
        if not (0<=age<=24) or m["projection"]!="KFS-730x735-v1" or (m["width"],m["height"])!=(1460,1470) or not re.fullmatch(r"ims-\d{8}T\d{6}Z\.png",m["image"]):
            return None,{"mode":"native_only","reason":"IMS absent, too old or invalid for initialization","ims_date":m.get("date")}
        with Image.open(root/m["image"]) as im:
            if im.size!=(1460,1470):raise ValueError("IMS projection")
            a=np.asarray(im.convert("RGBA"))
        snow=(a[:,:,0]==70)&(a[:,:,1]==195)&(a[:,:,2]==255)&(a[:,:,3]>0)
        known=(a[:,:,3]==0)|snow
        # A snow/clear decision requires a majority of valid 1-km pixels.
        fraction=snow.reshape(H,2,W,2).mean(axis=(1,3))
        valid=known.reshape(H,2,W,2).all(axis=(1,3))
        observed=np.where(valid,fraction>=.5,np.nan)
        return observed,{"mode":"ims_anchored","ims_date":m["date"],"age_hours":round(age,2),"confidence_weight":round(max(0.,1-age/24),3)}
    except (OSError,ValueError,KeyError,TypeError):
        return None,{"mode":"native_only","reason":"IMS unavailable or invalid"}

def hybrid_initial(native,observed,weight):
    if observed is None:return native.copy()
    # Do not infer thickness from satellite cover: use 0.5 cm only as a
    # provisional shallow snow seed where IMS sees snow but the model does not.
    # An older analysis has progressively less influence.
    corrected=np.where(observed==1,np.maximum(native,.5),0.)
    return np.where(np.isfinite(observed)&np.isfinite(native),
                    native*(1-weight)+corrected*weight,native).astype("float32")

def hybrid_advance(previous,old,new,elapsed_hours):
    # Native land-model depth tendencies already include snowfall, melting,
    # compaction and other processes. Apply signed changes, not repeated totals.
    # Fade the initial anomaly over 24 h; no extrapolation of missing data.
    valid=np.isfinite(old)&np.isfinite(new)&np.isfinite(previous)
    delta=new-old
    anomaly=previous-old
    retained=anomaly*np.exp(-elapsed_hours/12.)
    result=np.maximum(0.,new+retained)
    # When native depth decreases, don't let fading a negative initial anomaly
    # create artificial accumulation; likewise don't reverse native snowfall
    # solely because a positive initial anomaly relaxes.
    result=np.where(delta<0,np.minimum(previous,result),result)
    result=np.where(delta>0,np.maximum(previous,result),result)
    # No native change: relax excess snow only if model indicates no snow;
    # never create snow just by relaxing an initial snow-free correction.
    result=np.where(delta==0,np.minimum(previous,result),result)
    return np.where(valid,result,np.nan).astype("float32")

def render_cover(v,path):
    idx=np.where(np.isfinite(v),np.where(v>=LEVELS[0],1,0),2).astype(np.uint8)
    im=Image.fromarray(idx,mode="P")
    im.putpalette([0,0,0,255,255,255,125,145,160]+[0]*759)
    im.save(path,transparency=bytes([0,255,150]),optimize=True)

def self_test_hybrid():
    native=np.array([0.,3.,1.,np.nan],dtype=np.float32)
    anchor=np.array([1.,0.,np.nan,1.])
    initial=hybrid_initial(native,anchor,1.)
    assert np.allclose(initial[:3],[.5,0.,1.]) and np.isnan(initial[3])
    rising=hybrid_advance(initial,native,np.array([1.,4.,2.,0.]),.25)
    assert rising[0]>initial[0] and rising[1]>initial[1] and np.isnan(rising[3])
    falling=hybrid_advance(rising,np.array([1.,4.,2.,0.]),np.array([0.,3.,1.,0.]),.25)
    assert np.all(falling[:3]<=rising[:3]) and np.all(falling[:3]>=0)
    dry=hybrid_advance(np.array([0.]),np.array([3.]),np.array([3.]),.25)
    assert dry[0]==0
    assert np.allclose(hybrid_initial(native,None,0)[:3],native[:3])
    print("Hybrid snow self-tests passed",flush=True)

def main():
    self_test_hybrid()
    start=dt.datetime.now(UTC).replace(minute=0,second=0,microsecond=0)
    # Native hourly ICON-EU states, with quarter-hour frames retained for
    # current conditions. Never extrapolate an unavailable forecast hour.
    for horizon in (48,24,2):
        try:
            eu,base=model_frames("icon-eu",start,start+dt.timedelta(hours=horizon))
            if min(np.isfinite(v).mean() for v in base)<.85:
                raise RuntimeError("ICON-EU insufficient national coverage")
            break
        except Exception as e:
            print("ICON-EU horizon",horizon,str(e)[:200],flush=True)
            if horizon==2:raise
    models={"icon-eu":eu.isoformat()}
    detail_horizon=-1
    eu_base=list(base)
    # Prefer the longest available fine-grid forecast, without extrapolation.
    for detail_hours in sorted({min(horizon,h) for h in (36,24,12,6)},reverse=True):
        try:
            d2,detail=model_frames("icon-d2",start,start+dt.timedelta(hours=detail_hours))
            if abs((d2-eu).total_seconds())>6*3600:
                raise ValueError("ICON-D2 run too far from ICON-EU")
            for i,d in enumerate(detail):
                base[i]=np.where(np.isfinite(d),d,base[i])
            detail_horizon=detail_hours
            models["icon-d2"]=d2.isoformat()
            break
        except Exception as e:
            print("ICON-D2 horizon",detail_hours,str(e)[:200],flush=True)
    if detail_horizon<0:print("ICON-D2 unavailable; national ICON-EU retained",flush=True)
    out=Path("data/snow-depth");out.mkdir(parents=True,exist_ok=True)
    frames=[]
    # Preserve the preceding published manifest for clients with cached metadata.
    previous_files=set()
    try:
        prior=json.loads((out/"latest.json").read_text())
        previous_files={f[k] for f in prior.get("frames",[]) for k in ("file","cover_file") if k in f}
    except (OSError,ValueError,TypeError):
        pass
    stamp=eu.strftime("%Y%m%d%H")
    # Retain native depth product and generate a separate, white coverage product.
    observed,hybrid_meta=observed_anchor(start)
    # Avoid a fictitious snowfall/melt jump when fine-grid coverage ends:
    # transition the hybrid product to ICON-EU over the final six hours.
    hybrid_base=[]
    for i,vals in enumerate(base):
        if 0<=detail_horizon<horizon and i<=detail_horizon:
            weight=min(1.,max(0.,(detail_horizon-i)/6.))
            both=np.isfinite(vals)&np.isfinite(eu_base[i])
            hybrid_base.append(np.where(both,weight*vals+(1-weight)*eu_base[i],vals))
        else:
            hybrid_base.append(vals)
    previous_native=hybrid_base[0]
    state=hybrid_initial(previous_native,observed,hybrid_meta.get("confidence_weight",0.))
    cover_stamp=start.strftime("%Y%m%d%H")
    for k in range(4*horizon+1):
        h=k//4;f=(k%4)/4
        vals=base[h] if f==0 else interpolate(base[h],base[h+1],f)
        valid=start+dt.timedelta(minutes=15*k)
        file=f"depth-{stamp}-{valid:%Y%m%d%H%M}.png"
        render(vals,out/file)
        native=hybrid_base[h] if f==0 else interpolate(hybrid_base[h],hybrid_base[h+1],f)
        if k:
            state=hybrid_advance(state,previous_native,native,.25) if observed is not None else native
        previous_native=native
        cover_file=f"cover-{cover_stamp}-{valid:%Y%m%d%H%M}.png"
        render_cover(state,out/cover_file)
        frames.append({"valid_utc":valid.isoformat(),"file":file,"valid_pixels":int(np.isfinite(vals).sum()),"snow_pixels":int((vals>=.2).sum()),"icon_d2":k<=4*detail_horizon,"cover_file":cover_file,"cover_snow_pixels":int((state>=.2).sum())})
    manifest={"schema":1,"projection":"KFS-730x735-v1","width":W,"height":H,"method":"native_model_depth_linear_15min","models":models,"units":"cm","levels":LEVELS.tolist(),"colors":COLORS,"frames":frames,"forecast_hours":horizon,"coverage":{"method":"kfs_ims_native_depth_tendency_v1","interval_minutes":15,"threshold_cm":.2,**hybrid_meta},"published_utc":dt.datetime.now(UTC).isoformat()}
    (out/"latest.json").write_text(json.dumps(manifest,separators=(",",":"))+"\n")
    # Retain the previous day's images so cached manifests do not break.
    keep={f[key] for f in frames for key in ("file","cover_file")}
    for p in list(out.glob("depth-*.png"))+list(out.glob("cover-*.png")):
        if p.name in keep or p.name in previous_files:continue
        try:cycle=dt.datetime.strptime(p.stem.split("-")[1],"%Y%m%d%H").replace(tzinfo=UTC)
        except ValueError:continue
        if cycle<start-dt.timedelta(hours=4):p.unlink()
    print(json.dumps(manifest),flush=True)
if __name__=="__main__":main()
