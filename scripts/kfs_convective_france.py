#!/usr/bin/env python3
"""France experimental IFS ingredient maps, not a calibrated severe-risk forecast."""
import json
from datetime import datetime, timezone, timedelta
from matplotlib.colors import ListedColormap, BoundaryNorm
from pathlib import Path
from tempfile import TemporaryDirectory
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import cartopy.crs as ccrs
import cartopy.feature as cf
from eccodes import codes_grib_new_from_file,codes_get,codes_get_array,codes_get_values,codes_release
from ecmwf.opendata import Client
from kfs_convective_ifs_pilot import SURFACE,PRESSURE,LEVELS
from kfs_convective_expert import diagnose,number

OUT=Path("orages-expert-france")
STEPS=(12,24,48)
# Preserve displayed map cadence; compute additional ingredients without rendering PNGs.
RISK_STEPS=tuple(range(3,49,3))
RES=0.25
LAT=np.arange(41.0,52.01,RES)
LON=np.arange(-6.0,10.01,RES)
X,Y=np.meshgrid(LON,LAT)
SHAPE=X.shape
MAPS={
 "mucape_jkg":("MUCAPE","J/kg",[0,10,25,50,100,250,500,1000,1500,2500,4000],"KFS_MUCAPE"),
 "shear_10m_6km_ms":("Cisaillement 10 m – 6 km","m/s",[0,5,10,15,20,25,30,40],"viridis"),
 "lapse_700_500_k_km":("Gradient thermique 700–500 hPa","K/km",[0,4,5,6,6.5,7,7.5,8.5,10],"YlOrRd"),
 "freezing_level_agl_m":("Niveau de congélation","m AGL",[0,250,500,1000,1500,2000,3000,4000,5000],"viridis"),
 "surface_lcl_approx_agl_m":("LCL de surface (approx.)","m AGL",[0,250,500,750,1000,1500,2000,3000],"viridis"),
 "convective_3h_mm":("Précipitations convectives sur 3 h","mm",[0,0.1,0.5,1,2,5,10,20,40],"YlGnBu"),
 "severe_environment":("Environnement orageux conditionnel","classe",[-0.5,0.5,1.5,2.5,3.5],"KFS_ENV"),
 "shear_10m_1km_ms":("Cisaillement 10 m – 1 km (approché)","m/s",[0,3,6,9,12,15,20,25],"viridis"),
 "shear_10m_3km_ms":("Cisaillement 10 m – 3 km","m/s",[0,5,10,15,20,25,30,40],"viridis"),
 "srh_10m_3km_approx_m2s2":("Hélicité relative 10 m – 3 km (approchée)","m²/s²",[-300,-200,-100,-50,0,50,100,150,200,300,450],"RdBu_r"),
 "hail_growth_layer_depth_m":("Épaisseur couche −10 à −30 °C","m",[0,500,1000,1500,2000,2500,3000,3500,4500],"viridis"),
 "temperature_500_c":("Température à 500 hPa","°C",[-45,-40,-35,-30,-25,-20,-15,-10,-5],"RdYlBu_r"),
 "hail_environment":("Potentiel conditionnel de grêle","classe",[-0.5,0.5,1.5,2.5,3.5],"KFS_ENV"),
 "large_hail_environment":("Environnement favorable à la grosse grêle","classe",[-0.5,0.5,1.5,2.5,3.5],"KFS_ENV"),
 "tornado_environment":("Environnement de rotation basse couche","classe",[-0.5,0.5,1.5,2.5,3.5],"KFS_ENV"),
 "lightning_environment":("Potentiel électrique indirect","classe",[-0.5,0.5,1.5,2.5,3.5],"KFS_ENV"),
 "mucape_shear_product":("Produit vitesse convective × cisaillement","m²/s²",[0,100,250,500,750,1000,1500,2500],"YlOrRd"),
}
def read_grid(path,run,step):
    fields={}
    with open(path,"rb") as f:
        while (g:=codes_grib_new_from_file(f)) is not None:
            try:
                if int(codes_get(g,"dataDate"))!=int(run.strftime("%Y%m%d")) or int(codes_get(g,"dataTime"))!=run.hour*100 or int(codes_get(g,"endStep"))!=step:
                    raise ValueError("Unexpected run or step")
                key=(codes_get(g,"shortName"),int(codes_get(g,"level")) if codes_get(g,"typeOfLevel")=="isobaricInhPa" else None)
                if key in fields:raise ValueError("Duplicate "+str(key))
                if key==("cp",None):
                    if int(codes_get(g,"startStep"))!=0 or codes_get(g,"units")!="m":
                        raise ValueError("CP not run-accumulated in metres")
                la=np.asarray(codes_get_array(g,"latitudes"))
                lo=(np.asarray(codes_get_array(g,"longitudes"))+180)%360-180
                val=np.asarray(codes_get_values(g),dtype=float)
                miss=float(codes_get(g,"missingValue"))
                good=(la>=LAT[0]-1e-6)&(la<=LAT[-1]+1e-6)&(lo>=LON[0]-1e-6)&(lo<=LON[-1]+1e-6)
                row=np.rint((la[good]-LAT[0])/RES).astype(int)
                col=np.rint((lo[good]-LON[0])/RES).astype(int)
                if len(row)!=X.size or len(np.unique(row*len(LON)+col))!=X.size or not np.allclose(la[good],LAT[row],atol=1e-6) or not np.allclose(lo[good],LON[col],atol=1e-6):
                    raise ValueError("Not the expected regular 0.25 degree grid")
                a=np.full(SHAPE,np.nan)
                v=val[good];v[(v==miss)|(~np.isfinite(v))|(abs(v)>1e20)]=np.nan
                a[row,col]=v
                fields[key]=a
            finally:codes_release(g)
    return fields

def calculate(surface,terrain,profile):
    results={k:np.full(SHAPE,np.nan) for k in MAPS}
    for i,j in np.ndindex(SHAPE):
        def get(d,k):
            x=float(d[k][i,j])
            return x if number(x) else None
        def s(k):return get(surface,(k,None))
        sp=s("sp");ground=get(terrain,("z",None))
        if not number(sp) or sp<=0 or not number(ground):continue
        surf={"p":sp/100,"t2":s("2t"),"td2":s("2d"),"u10":s("10u"),"v10":s("10v"),"u100":s("100u"),"v100":s("100v"),"mucape":s("mucape")}
        rows=[]
        for p in LEVELS:
            z=get(profile,("z",p))
            if not number(z) or p>=surf["p"]:continue
            rows.append({"p":p,"z":(z-ground)/9.80665,**{k:get(profile,(k,p)) for k in ("t","u","v","q")}})
        d=diagnose(surf,rows)
        for k,a in results.items():
            if number(d.get(k)):a[i,j]=d[k]
    return results

def environment(cape,shear):
    # Heuristic ingredient classes, NOT calibrated occurrence or severity.
    valid=np.isfinite(cape)&np.isfinite(shear)
    a=np.full(cape.shape,np.nan)
    a[valid]=0
    a[valid&(cape>=150)&(shear>=10)]=1
    a[valid&(cape>=500)&(shear>=15)]=2
    a[valid&(cape>=1000)&(shear>=20)]=3
    return a

EXPERT_KEYS=("hail_environment","large_hail_environment","tornado_environment","lightning_environment")

def expert_classes(a):
    """Trial thresholds, not calibrated probabilities or predicted diameters.
    Inspired by doi:10.1175/MWR-D-16-0384.1 and doi:10.5194/nhess-23-3651-2023.
    Missing ingredients stay missing.
    """
    c=a["mucape_jkg"]; s=a["shear_10m_6km_ms"]
    l=a["lapse_700_500_k_km"]; t=a["temperature_500_c"]
    z=a["freezing_level_agl_m"]; g=a["hail_growth_layer_depth_m"]
    lo=a["shear_10m_1km_ms"]; h=a["srh_10m_3km_approx_m2s2"]
    lcl=a["surface_lcl_approx_agl_m"]; p=a["convective_3h_mm"]
    def classify(inputs,conditions):
        valid=np.logical_and.reduce([np.isfinite(x) for x in inputs])
        out=np.full(c.shape,np.nan); out[valid]=0
        for i,mask in enumerate(conditions,1):
            out[valid&mask]=i
        return out
    hail=classify((c,l,t,z,g),[
        (c>=100)&(l>=5.5)&(t<=-10)&(z<=4000)&(g>=500),
        (c>=350)&(l>=6)&(t<=-15)&(z<=3500)&(g>=1000),
        (c>=800)&(l>=6.5)&(t<=-18)&(z<=3000)&(g>=1500)])
    large=classify((c,s,l,t,z,g),[
        (c>=350)&(s>=12)&(l>=6)&(t<=-15)&(z<=4000)&(g>=1000),
        (c>=800)&(s>=18)&(l>=6.5)&(t<=-18)&(z<=3500)&(g>=1500),
        (c>=1500)&(s>=23)&(l>=7)&(t<=-20)&(z<=3500)&(g>=1800)])
    # Approximate IFS 0-3 km SRH is not near-ground SRH.
    tornado=classify((c,s,lo,h,lcl),[
        (c>=100)&(s>=12)&(lo>=5)&(h>=50)&(lcl<=1500),
        (c>=300)&(s>=18)&(lo>=8)&(h>=100)&(lcl<=1200),
        (c>=600)&(s>=22)&(lo>=12)&(h>=150)&(lcl<=1000)])
    electric=classify((c,t,p),[
        (c>=50)&(t<=-10)&(p>=.1),
        (c>=250)&(t<=-15)&(p>=.5),
        (c>=800)&(t<=-20)&(p>=2)])
    return dict(zip(EXPERT_KEYS,(hail,large,tornado,electric)))

def selftest_expert():
    a={k:np.array([v,0.,np.nan,v]) for k,v in {
      "mucape_jkg":1600,"shear_10m_6km_ms":25,"lapse_700_500_k_km":7.5,
      "temperature_500_c":-25,"freezing_level_agl_m":2500,
      "hail_growth_layer_depth_m":2200,"shear_10m_1km_ms":14,
      "srh_10m_3km_approx_m2s2":180,"surface_lcl_approx_agl_m":750,
      "convective_3h_mm":3}.items()}
    a["convective_3h_mm"][3]=0
    for k,v in expert_classes(a).items():
        assert v[0]==3 and v[1]==0 and np.isnan(v[2])
        assert v[3]==(0 if k=="lightning_environment" else 3)
    a["shear_10m_1km_ms"][0]=np.nan
    assert np.isnan(expert_classes(a)["tornado_environment"][0])

def selftest_environment():
    a=environment(np.array([0,200,600,1200,1200,np.nan]),np.array([30,12,16,22,5,22]))
    assert np.allclose(a[:5],[0,1,2,3,0]) and np.isnan(a[5])

def render(key,a,run,step,convective=None):
    title,unit,levels,cmap=MAPS[key]
    fig=plt.figure(figsize=(9,8),dpi=115)
    ax=fig.add_subplot(111,projection=ccrs.LambertConformal(central_longitude=2,central_latitude=46.5))
    ax.set_extent([-5.8,9.8,41.2,51.5],crs=ccrs.PlateCarree())
    ax.set_facecolor("#dce4eb")
    coverage=float(np.isfinite(a).mean())
    if coverage<.5:
        if key in EXPERT_KEYS or key in ("srh_10m_3km_approx_m2s2","hail_growth_layer_depth_m","temperature_500_c","shear_10m_1km_ms","shear_10m_3km_ms"):
            plt.close(fig)
            return {"file":None,"coverage":round(coverage,3),"unit":unit,"status":"insufficient_coverage"}
        raise ValueError("Insufficient coverage for "+key)
    categorical=key=="severe_environment" or key in EXPERT_KEYS
    if categorical:
        cmap=ListedColormap(["#e5e9e9","#f6db68","#ec9851","#c7474a"])
    extend="neither" if categorical else "both"
    norm=None
    if key=="mucape_jkg":
        # Keep the scale fixed across runs; distinguish near-zero winter instability.
        cmap=ListedColormap(["#e8edf0","#d1ecf3","#9ed7ec","#5fb6df","#91d18a","#f6df70","#f5af55","#ec7844","#c94549","#873472"])
        cmap.set_over("#50245e")
        cmap.set_bad("#aeb6bf")
        norm=BoundaryNorm(levels,cmap.N)
        extend="max"
    im=ax.contourf(X,Y,np.ma.masked_invalid(a),levels=levels,cmap=cmap,norm=norm,extend=extend,transform=ccrs.PlateCarree())
    if categorical and key!="lightning_environment" and convective is not None:
        # Distinguish favorable ingredients from a modelled convection signal.
        if np.any(np.isfinite(convective)&(convective>=.2)):
            ax.contour(X,Y,np.ma.masked_invalid(convective),levels=[.2],colors=["#365aa4"],linewidths=1.2,transform=ccrs.PlateCarree())
    ax.add_feature(cf.BORDERS.with_scale("50m"),linewidth=.8)
    ax.coastlines("50m",linewidth=.8)
    for name,lat,lon in (("Brest",48.39,-4.49),("Paris",48.86,2.35),("Lille",50.63,3.06),("Bordeaux",44.84,-.58),("Lyon",45.76,4.84),("Marseille",43.30,5.37),("Strasbourg",48.58,7.75),("Toulouse",43.60,1.44),("Nantes",47.22,-1.55)):
        ax.plot(lon,lat,"k.",ms=2,transform=ccrs.PlateCarree())
        ax.text(lon+.09,lat+.07,name,fontsize=7,transform=ccrs.PlateCarree())
    valid=run+timedelta(hours=step)
    ax.set_title(f"KFS Orages Expert • {title}\nIFS 0,25° | {valid:%d/%m %H:%M} UTC (H+{step})")
    cb=fig.colorbar(im,ax=ax,orientation="horizontal",pad=.06,shrink=.85,label=unit)
    if categorical:
        cb.set_ticks([0,1,2,3],labels=["Non marqué","Faible","Favorable","Très favorable"])
    note="Si un orage se déclenche. Classes heuristiques non calibrées ; ni probabilité ni vigilance." if categorical else "Expérimental : ingrédient environnemental, ni probabilité ni vigilance."
    if categorical and key!="lightning_environment":
        note+="\nContour bleu : pluie convective IFS ≥ 0,2 mm durant les 3 h précédentes, pas confirmation d'orage."
    if key=="tornado_environment":
        note+="\nCisaillement / SRH IFS approximatifs : ni détection ni prévision de tornade."
    elif key=="large_hail_environment":
        note+="\nAucun diamètre en cm : conditions de croissance uniquement."
    elif key=="lightning_environment":
        note="Proxy CAPE / température / pluie convective, non calibré ; ni LPI ni nombre d'éclairs."
    elif key in ("srh_10m_3km_approx_m2s2","shear_10m_1km_ms"):
        note+="\nProfils verticaux espacés : approximation, pas de diagnostic tornadique."
    fig.text(.5,.025,note,ha="center",fontsize=8)
    filename=f"{key}-h{step:03d}.png"
    fig.savefig(OUT/filename,bbox_inches="tight")
    plt.close(fig)
    result={"file":filename,"coverage":round(float(np.isfinite(a).mean()),3),"unit":unit}
    if key=="mucape_jkg":
        values=a[np.isfinite(a)]
        result["statistics"]={"min":float(np.min(values)),"median":float(np.median(values)),"p95":float(np.percentile(values,95)),"max":float(np.max(values)),"fraction_below_10":float(np.mean(values<10)),"fraction_at_least_100":float(np.mean(values>=100))}
    return result

def main():
    selftest_environment()
    selftest_expert()
    OUT.mkdir(exist_ok=True)
    client=Client(source="ecmwf",model="ifs",resol="0p25")
    run=client.latest(stream="oper",type="fc",step=max(STEPS),param=["mucape"]).replace(tzinfo=timezone.utc)
    base=dict(date=run.strftime("%Y%m%d"),time=run.hour,stream="oper",type="fc")
    catalog={"schema":1,"source":"ECMWF IFS Open Data","run_utc":run.isoformat(),"resolution_deg":RES,"experimental":True,"probability":False,"environment_method":"conditional heuristic MUCAPE and 10m–6km shear; not a severity forecast","helicity_method":"approximate Bunkers-style right mover using height-weighted wind, 10m surface proxy, coarse pressure levels","hail_layer_method":"first downward temperature crossings -10 and -30 C, no hail size forecast","steps":{}}
    catalog["expert_method"]={"status":"experimental_uncalibrated","source":"IFS 0.25 degree","classes":["Non marqué","Faible","Favorable","Très favorable"],"conditional_hail":True,"hail_diameter_cm":None,"tornado_probability":None,"lightning_flash_rate":None,"lightning_method":"MUCAPE, T500, modelled convective precipitation; not native LPI","references":["https://doi.org/10.1175/MWR-D-16-0384.1","https://doi.org/10.5194/nhess-23-3651-2023"]}
    with TemporaryDirectory() as tmp:
        def retrieve(name,step,params,**kw):
            path=str(Path(tmp)/name)
            client.retrieve(**base,step=step,param=params,target=path,**kw)
            fields=read_grid(path,run,step)
            Path(path).unlink()
            return fields
        terrain=retrieve("terrain.grib2",0,["z"],levtype="sfc")
        risk_steps={}
        for step in RISK_STEPS:
            s=retrieve("surface.grib2",step,SURFACE,levtype="sfc")
            p=retrieve("profile.grib2",step,PRESSURE,levtype="pl",levelist=LEVELS)
            a=calculate(s,terrain,p)
            before=retrieve("cp-before.grib2",step-3,["cp"],levtype="sfc")[("cp",None)]
            after=retrieve("cp-after.grib2",step,["cp"],levtype="sfc")[("cp",None)]
            delta=(after-before)*1000
            # Negative differences beyond rounding tolerance mean invalid accumulation.
            a["convective_3h_mm"]=np.where(delta>=-0.01,np.maximum(0,delta),np.nan)
            a["severe_environment"]=environment(a["mucape_jkg"],a["shear_10m_6km_ms"])
            a.update(expert_classes(a))
            np.savez_compressed(OUT/f"ingredients-h{step:03d}.npz",lat=LAT,lon=LON,**a)
            valid=(run+timedelta(hours=step)).isoformat()
            risk_steps[str(step)]={"valid_utc":valid,"coverage":{k:round(float(np.isfinite(v).mean()),4) for k,v in a.items()}}
            if step in STEPS:
                maps={k:render(k,v,run,step,a["convective_3h_mm"]) for k,v in a.items()}
                catalog["steps"][str(step)]={"valid_utc":valid,"maps":maps}
            print("KFS numerical step",step,risk_steps[str(step)]["coverage"]["severe_environment"],flush=True)
        catalog["risk_steps"]=risk_steps
    (OUT/"latest.json").write_text(json.dumps(catalog,indent=2,allow_nan=False)+"\n")
    print("KFS France experimental maps:",X.size,"grid points;",len(STEPS)*len(MAPS),"maps")
if __name__=="__main__":
    main()
