#!/usr/bin/env python3
"""Experimental conditional organization + IFS convective signal, never probability.
Uses the exact same run and grid as the ingredient maps. Three-hour accumulation
is computed from cumulative GRIB fields, not from daily maxima.
"""
import json
from datetime import datetime,timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import numpy as np
import matplotlib.pyplot as plt
from matplotlib.colors import ListedColormap,BoundaryNorm
import cartopy.crs as ccrs
import cartopy.feature as cf
from ecmwf.opendata import Client
from eccodes import codes_grib_new_from_file,codes_get,codes_release
from kfs_convective_france import OUT,X,Y,read_grid

LABELS=["Pas de signal conjoint","Environnement favorable","Organisation possible","Organisation marquée"]
COLORS=["#edf0ea","#a9d8a6","#f3cf69","#da8052"]

def classify(cape,shear):
    # Provisional thresholds for joint ingredients only, not calibrated severity.
    result=np.full(cape.shape,np.nan)
    ok=np.isfinite(cape)&np.isfinite(shear)&(cape>=0)&(shear>=0)
    result[ok]=0
    result[ok&(cape>=100)&(shear>=8)]=1
    result[ok&(cape>=500)&(shear>=15)]=2
    result[ok&(cape>=1000)&(shear>=20)]=3
    return result

def interval_mm(a,b):
    diff=(b-a)*1000
    # Allow only small packing noise; negative accumulations remain missing.
    return np.where(np.isfinite(diff)&(diff>=-.15),np.maximum(diff,0),np.nan)

def cp_grid(client,run,step,tmp):
    path=str(Path(tmp)/f"cp-{step}.grib2")
    client.retrieve(date=run.strftime("%Y%m%d"),time=run.hour,stream="oper",type="fc",
                    step=step,param=["cp"],levtype="sfc",target=path)
    with open(path,"rb") as f:
        g=codes_grib_new_from_file(f)
        if g is None:raise ValueError("Empty cp")
        try:
            if codes_get(g,"stepType")!="accum" or int(codes_get(g,"startStep"))!=0 or codes_get(g,"units")!="m":
                raise ValueError("Unexpected cp units or accumulation period")
        finally:codes_release(g)
    return read_grid(path,run,step)[("cp",None)]

def render(grade,cp,run,step,path):
    projection=ccrs.PlateCarree()
    fig=plt.figure(figsize=(10,9),dpi=120)
    ax=fig.add_subplot(111,projection=ccrs.LambertConformal(central_longitude=2,central_latitude=46.5))
    ax.set_extent([-5.8,9.8,41.2,51.5],crs=projection)
    ax.set_facecolor("#c8cbd0")
    bounds=[-.5,.5,1.5,2.5,3.5]
    cmap=ListedColormap(COLORS)
    im=ax.contourf(X,Y,np.ma.masked_invalid(grade),levels=bounds,cmap=cmap,norm=BoundaryNorm(bounds,4),transform=projection,corner_mask=False)
    # Dotted contour indicates modeled convective precipitation, not observed lightning.
    if np.isfinite(cp).any() and np.nanmin(cp)<.5<np.nanmax(cp):
        ax.contour(X,Y,np.ma.masked_invalid(cp),levels=[.5],colors=["#3159ac"],linestyles="dotted",linewidths=1.4,transform=projection)
    ax.add_feature(cf.BORDERS.with_scale("50m"),linewidth=.7)
    ax.coastlines("50m",linewidth=.7)
    for name,lat,lon in (("Brest",48.39,-4.49),("Paris",48.86,2.35),("Lille",50.63,3.06),("Bordeaux",44.84,-.58),("Lyon",45.76,4.84),("Marseille",43.30,5.37),("Strasbourg",48.58,7.75),("Toulouse",43.60,1.44)):
        ax.plot(lon,lat,"k.",ms=2,transform=projection)
        ax.text(lon+.08,lat+.06,name,fontsize=7,transform=projection)
    valid=run+timedelta(hours=step)
    ax.set_title(f"KFS ORAGES EXPERT — environnement convectif\nIFS 0,25° • {valid:%d/%m %H:%M} UTC (H+{step})")
    cb=fig.colorbar(im,ax=ax,orientation="horizontal",ticks=[0,1,2,3],pad=.07,shrink=.95)
    cb.ax.set_xticklabels(LABELS,fontsize=7)
    fig.text(.5,.045,"Pointillés bleus : précipitations convectives IFS ≥ 0,5 mm / 3 h.",ha="center",fontsize=9)
    fig.text(.5,.022,"Classes expérimentales conditionnelles, non calibrées. Ni probabilité, ni vigilance.",ha="center",fontsize=9)
    fig.savefig(path,bbox_inches="tight");plt.close(fig)

def selftest():
    a=classify(np.array([0,100,500,1000,np.nan]),np.array([0,8,15,20,25]))
    assert np.allclose(a[:4],[0,1,2,3]) and np.isnan(a[4])
    b=interval_mm(np.array([0,.002,.003]),np.array([.001,.001,.003]))
    assert np.allclose(b[[0,2]],[1,0]) and np.isnan(b[1])

def main():
    selftest()
    path=OUT/"latest.json"
    catalog=json.loads(path.read_text())
    run=datetime.fromisoformat(catalog["run_utc"])
    client=Client(source="ecmwf",model="ifs",resol="0p25")
    with TemporaryDirectory() as tmp:
        for k,entry in catalog["steps"].items():
            step=int(k)
            with np.load(OUT/f"ingredients-h{step:03d}.npz") as d:
                grade=classify(d["mucape_jkg"],d["shear_10m_6km_ms"])
            cp=interval_mm(cp_grid(client,run,step-3,tmp),cp_grid(client,run,step,tmp))
            if min(np.isfinite(cp).mean(),np.isfinite(grade).mean())<.9:raise ValueError("Incomplete synthesis")
            name=f"environment-convective-h{step:03d}.png"
            render(grade,cp,run,step,OUT/name)
            np.savez_compressed(OUT/f"synthesis-h{step:03d}.npz",conditional_class=grade,convective_mm_3h=cp)
            entry["synthesis"]={"file":name,"conditional_only":True,"thresholds_calibrated":False,
                "classes":LABELS,"convective_interval_utc":[(run+timedelta(hours=step-3)).isoformat(),entry["valid_utc"]],
                "convective_signal_threshold_mm":.5,"not_tornado_hail_probability":True}
    path.write_text(json.dumps(catalog,indent=2,ensure_ascii=False)+"\n")
if __name__=="__main__":main()
