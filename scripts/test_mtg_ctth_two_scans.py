#!/usr/bin/env python3
"""Experimental two-scan CTTH decoding test. No production publication."""
import datetime as dt, json, os, tempfile, zipfile
from pathlib import Path
import numpy as np
from netCDF4 import Dataset
from satpy import Scene
from collect_mtg_cloud_mask import product_end, iso, UTC, LON0, LAT0, STEP, NX, NY
from probe_mtg_ctth_schema import plain, COLLECTION, LIMIT

def get_product(product, root):
    zpath=root/"product.zip"
    with product.open() as src,zpath.open("wb") as dst:
        total=0
        while chunk:=src.read(1024*1024):
            total+=len(chunk)
            if total>LIMIT: raise ValueError("archive limit")
            dst.write(chunk)
    with zipfile.ZipFile(zpath) as z:
        members=[m for m in z.infolist() if m.filename.lower().endswith(".nc")]
        if len(members)!=1 or members[0].file_size>LIMIT: raise ValueError("unexpected CTTH files")
        m=members[0]; path=root/Path(m.filename).name
        with z.open(m) as src,path.open("wb") as dst:
            total=0
            while chunk:=src.read(1024*1024):
                total+=len(chunk)
                if total>m.file_size or total>LIMIT: raise ValueError("expanded size limit")
                dst.write(chunk)
    return path


def parallax_audit(area, xx, yy, valid, height, dlat, dlon, projection):
    """Independent geodetic ray intersection; diagnostic only, no remapping."""
    from pyproj import CRS, Transformer
    take=np.flatnonzero(valid & np.isfinite(dlat) & np.isfinite(dlon) & (height>=500))
    if not take.size: return {"n":0,"validated":False}
    take=take[::max(1,int(np.ceil(take.size/4000)))]
    row=yy.ravel()[take]; col=xx.ravel()[take]
    h=height.ravel()[take].astype(float)
    a=float(projection["semi_major_axis"]); b=float(projection["semi_minor_axis"])
    sat_h=float(projection["perspective_point_height"])
    sat_lon=float(projection["longitude_of_projection_origin"])
    crs_geo=CRS.from_proj4(f"+proj=longlat +a={a} +b={b} +type=crs")
    crs_xyz=CRS.from_proj4(f"+proj=geocent +a={a} +b={b} +units=m +type=crs")
    to_geo=Transformer.from_crs(area.crs,crs_geo,always_xy=True)
    to_xyz=Transformer.from_crs(crs_geo,crs_xyz,always_xy=True)
    from_xyz=Transformer.from_crs(crs_xyz,crs_geo,always_xy=True)
    xv,yv=area.get_proj_vectors()
    lon,lat=to_geo.transform(xv[col],yv[row])
    gx,gy,gz=to_xyz.transform(lon,lat,np.zeros_like(h))
    sx,sy,sz=to_xyz.transform(sat_lon,0.,sat_h)
    # Move from apparent surface pixel toward the spacecraft until the
    # independently computed ellipsoidal altitude matches cloud height.
    lo=np.zeros_like(h); hi=np.ones_like(h)
    for _ in range(32):
        t=(lo+hi)/2
        _,_,z=from_xyz.transform(gx+t*(sx-gx),gy+t*(sy-gy),gz+t*(sz-gz))
        lo=np.where(z<h,t,lo); hi=np.where(z>=h,t,hi)
    t=(lo+hi)/2
    clon,clat,z=from_xyz.transform(gx+t*(sx-gx),gy+t*(sy-gy),gz+t*(sz-gz))
    elat=clat-lat; elon=(clon-lon+180)%360-180
    slat=dlat.ravel()[take]; slon=dlon.ravel()[take]
    # Third implementation: public Satpy spherical-earth correction.
    from satpy.modifiers.parallax import get_parallax_corrected_lonlats
    from pyproj import Geod
    satpy_lon,satpy_lat=get_parallax_corrected_lonlats(sat_lon,0.,sat_h,lon,lat,h)
    _,_,model_distance=Geod(a=a,b=b).inv(clon,clat,satpy_lon,satpy_lat)
    _,_,product_distance=Geod(a=a,b=b).inv(clon,clat,lon+slon,lat+slat)
    # Test, but do not assume, a geodetic/geocentric latitude convention mismatch.
    gc_lat=np.rad2deg(np.arctan((b/a)**2*np.tan(np.deg2rad(lat))))
    gc_clat=np.rad2deg(np.arctan((b/a)**2*np.tan(np.deg2rad(clat))))
    lat_hypotheses={"geodetic":elat,"geocentric":gc_clat-gc_lat,
                    "mixed_geocentric_cloud":gc_clat-lat,
                    "mixed_geocentric_surface":clat-gc_lat,
                    "twice_geocentric_difference":elat+2*(gc_lat-lat)}

    def stats(v):
        v=np.asarray(v); v=v[np.isfinite(v)]
        return {"median":float(np.median(v)),"p90":float(np.percentile(v,90))} if v.size else None
    bands={}
    for low,high in ((500,3000),(3000,6000),(6000,10000),(10000,20000)):
        m=(h>=low)&(h<high)
        if m.any():
            bands[f"{low}-{high}m"]={"n":int(m.sum()),"expected_lat_deg":stats(elat[m]),"product_lat_deg":stats(slat[m])}
    return {"n":int(take.size),
            "satpy_vs_ellipsoid_m":stats(model_distance),
            "product_vs_ellipsoid_m":stats(product_distance),
            "latitude_convention_abs_error_deg":{k:stats(np.abs(slat-v)) for k,v in lat_hypotheses.items()},
            "expected_lat_deg":stats(elat),"expected_lon_deg":stats(elon),
            "product_lat_deg":stats(slat),"product_lon_deg":stats(slon),
            "add_lat_abs_error_deg":stats(np.abs(slat-elat)),
            "subtract_lat_abs_error_deg":stats(np.abs(-slat-elat)),
            "add_lon_abs_error_deg":stats(np.abs(slon-elon)),
            "subtract_lon_abs_error_deg":stats(np.abs(-slon-elon)),
            "height_residual_m":stats(np.abs(z-h)),"height_bands":bands,
            "validated":False,"note":"Independent ellipsoidal ray test only; CTTH height datum and product flags remain unverified."}

def experimental_remap(area, xx, yy, valid, temp, height, projection):
    """Regrid independently corrected cloud tops. Diagnostic, not public."""
    from satpy.modifiers.parallax import get_parallax_corrected_lonlats
    from pyproj import Transformer
    take=np.flatnonzero(valid)
    # Deduplicate native pixels prior to scattering them to the target grid.
    flat=yy.ravel()[take].astype(np.int64)*area.shape[1]+xx.ravel()[take]
    _,first=np.unique(flat,return_index=True)
    take=take[first]
    xv,yv=area.get_proj_vectors()
    lon,lat=Transformer.from_crs(area.crs,"EPSG:4326",always_xy=True).transform(xv[xx.ravel()[take]],yv[yy.ravel()[take]])
    h=height.ravel()[take].astype(float)
    t=temp.ravel()[take]
    cl,ca=get_parallax_corrected_lonlats(float(projection["longitude_of_projection_origin"]),0.,float(projection["perspective_point_height"]),lon,lat,h)
    ok=np.isfinite(cl)&np.isfinite(ca)&np.isfinite(t)&np.isfinite(h)
    ix=np.rint((cl[ok]-LON0)/STEP).astype(int)
    iy=np.rint((ca[ok]-LAT0)/STEP).astype(int)
    inside=(ix>=0)&(ix<NX)&(iy>=0)&(iy<NY)
    cl=cl[ok][inside]; ca=ca[ok][inside]; ix=ix[inside]; iy=iy[inside]
    h=h[ok][inside]; t=t[ok][inside]
    key=iy*NX+ix
    distance=(cl-(LON0+STEP*ix))**2*np.cos(np.deg2rad(ca))**2+(ca-(LAT0+STEP*iy))**2
    order=np.lexsort((distance,key))
    _,first=np.unique(key[order],return_index=True)
    choice=order[first]
    gt=np.full((NY,NX),np.nan,dtype=np.float32)
    gh=np.full_like(gt,np.nan)
    gt.ravel()[key[choice]]=t[choice]
    gh.ravel()[key[choice]]=h[choice]
    return {"source_native_pixels":int(take.size),"inside_target":int(key.size),
            "filled_target_pixels":int(choice.size),"target_fraction":float(choice.size/(NX*NY)),
            "collision_count":int(key.size-choice.size),
            "quality_validated":False,"eligible_for_publication":False,
            "method":"Satpy cloud height parallax; nearest native pixel to target centre; no interpolation"},gt,gh

def decode(path):
    scene=Scene(reader="fci_l2_nc",filenames=[str(path)])
    names=scene.available_dataset_names()
    name=next((n for n in ("cloud_top_temperature","ctth_tempe","ctt","cloud_top_temp") if n in names),None)
    if not name: raise ValueError("temperature dataset unavailable; names="+str(names))
    scene.load([name])
    area=scene[name].attrs.get("area")
    if area is None: raise ValueError("missing area")
    lon,lat=np.meshgrid(LON0+STEP*np.arange(NX),LAT0+STEP*np.arange(NY))
    x,y=area.get_array_indices_from_lonlat(lon,lat)
    geo=~(np.ma.getmaskarray(x)|np.ma.getmaskarray(y))
    xx=np.ma.filled(x,0).astype(int); yy=np.ma.filled(y,0).astype(int)
    with Dataset(path) as ds:
        projection={k:plain(ds.variables["mtg_geos_projection"].getncattr(k)) for k in ds.variables["mtg_geos_projection"].ncattrs()}
        v=ds.variables["cloud_top_temperature"]
        if tuple(v.shape)!=tuple(area.shape) or not np.isclose(float(v.scale_factor),.01) or int(v._FillValue)!=65535: raise ValueError("unexpected temperature packing")
        geo &= (xx>=0)&(xx<v.shape[1])&(yy>=0)&(yy<v.shape[0])
        if geo.mean()<.95: raise ValueError("poor geographic coverage")
        # Crop to the bounding rectangle to avoid materialising every full disk field.
        x0,x1=xx[geo].min(),xx[geo].max()+1; y0,y1=yy[geo].min(),yy[geo].max()+1
        def sample(key):
            v=ds.variables[key]
            a=np.ma.asarray(v[y0:y1,x0:x1],dtype=np.float32).filled(np.nan)
            out=np.full(lon.shape,np.nan,dtype=np.float32)
            out[geo]=a[yy[geo]-y0,xx[geo]-x0]
            return out
        temp=sample("cloud_top_temperature"); height=sample("cloud_top_height")
        dlat=sample("delta_latitude"); dlon=sample("delta_longitude")
        valid=np.isfinite(temp)&(temp>=170)&(temp<=330)&np.isfinite(height)&(height>=0)&(height<=20000)
        temp[~valid]=np.nan
        audit=parallax_audit(area,xx,yy,valid,height,dlat,dlon,projection)
        packing={k:{a:plain(ds.variables[k].getncattr(a)) for a in ds.variables[k].ncattrs()} for k in ('delta_latitude','delta_longitude','cloud_top_height')}
        # Verify packed signed values independently of netCDF auto-scaling.
        raw_checks={}
        for key,decoded in (("delta_latitude",dlat),("delta_longitude",dlon)):
            vv=ds.variables[key]
            vv.set_auto_maskandscale(False)
            try:
                raw=np.asarray(vv[y0:y1,x0:x1])
            finally:
                vv.set_auto_maskandscale(True)
            q=raw[yy[valid]-y0,xx[valid]-x0]
            mask=(q!=int(vv._FillValue))&np.isfinite(decoded[valid])
            manual=q[mask].astype(float)*float(vv.scale_factor)+float(getattr(vv,"add_offset",0.))
            delta=np.abs(manual-decoded[valid][mask])
            raw_checks[key]={"dtype":str(raw.dtype),"n":int(mask.sum()),
                              "max_decode_error_deg":float(delta.max()) if delta.size else None}
        audit["packed_value_checks"]=raw_checks

        qualities={}
        for k in ("quality_status","quality_overall_processing","quality_method","quality_rtm","quality_nwp_parameters","quality_MTG_parameters"):
            v=ds.variables[k]; a=sample(k)
            vals,counts=np.unique(a[valid&np.isfinite(a)],return_counts=True)
            qualities[k]={"attrs":{k:plain(v.getncattr(k)) for k in v.ncattrs()},"counts":{str(float(i)):int(n) for i,n in zip(vals,counts)}}
        def stats(a,mask):
            v=a[mask&np.isfinite(a)]
            return {"n":int(v.size),"min":float(v.min()),"median":float(np.median(v)),"max":float(v.max())} if v.size else {"n":0}
        remap,gt,gh=experimental_remap(area,xx,yy,valid,temp,height,projection)
        return (gt,gh),{"experimental_remap":remap,"geographic_fraction":float(geo.mean()),"retrieval_fraction":float(valid.mean()),"temperature_K":stats(temp,valid),"height_m":stats(height,valid),"parallax_delta_lat_deg":stats(dlat,valid),"parallax_delta_lon_deg":stats(dlon,valid),"projection":projection,"quality":qualities,"quality_validated":False,"parallax_applied":False,"parallax_audit":audit,"parallax_packing":packing}

def run():
    import eumdac
    now=dt.datetime.now(UTC)
    key,secret=(os.environ.get(k,"").strip() for k in ("EUMETSAT_CONSUMER_KEY","EUMETSAT_CONSUMER_SECRET"))
    if not key or not secret: raise RuntimeError("credentials unavailable")
    store=eumdac.DataStore(eumdac.AccessToken((key,secret)))
    candidates={}
    for p in store.get_collection(COLLECTION).search(dtstart=(now-dt.timedelta(minutes=100)).replace(tzinfo=None),dtend=now.replace(tzinfo=None)):
        try:
            end=product_end(p)
            if dt.timedelta(0)<=now-end<=dt.timedelta(minutes=70): candidates[end]=p
        except ValueError: pass
    if len(candidates)<2: raise RuntimeError("two observations unavailable")
    t=max(candidates)
    older=[v for v in candidates if dt.timedelta(minutes=5)<=t-v<=dt.timedelta(minutes=20)]
    if not older: raise RuntimeError("no consecutive observation")
    out=[]
    corrected=[]
    for stamp in (max(older),t):
        with tempfile.TemporaryDirectory() as tmp:
            fields,summary=decode(get_product(candidates[stamp],Path(tmp)))
            corrected.append(fields)
        summary["observation_utc"]=iso(stamp)
        out.append(summary)
    overlap=np.isfinite(corrected[0][0])&np.isfinite(corrected[1][0])
    # Report coverage only. Same-grid differences are not cloud motion tracking.
    coverage={"common_pixels":int(overlap.sum()),"common_fraction":float(overlap.mean()),
              "motion_tracking_applied":False,"cooling_computed":False}
    # A diagnostic gate, not an operational validation: tolerances are
    # provisional. Never mark CTTH as trusted just because geometry agrees.
    checks=[]
    for scan in out:
        audit=scan.get("parallax_audit",{})
        lat=audit.get("add_lat_abs_error_deg") or {}
        lon=audit.get("add_lon_abs_error_deg") or {}
        lat90=lat.get("p90"); lon90=lon.get("p90")
        enough=audit.get("n",0)>=100
        agreement=enough and lat90 is not None and lon90 is not None and lat90<=.03 and lon90<=.03
        checks.append({"observation_utc":scan["observation_utc"],"sample_count":audit.get("n",0),
                       "latitude_p90_abs_error_deg":lat90,"longitude_p90_abs_error_deg":lon90,
                       "geometric_agreement":bool(agreement),
                       "quality_validated":False,"eligible_for_publication":False,
                       "reason":"quality flags and geometry require independent validation" if agreement else "parallax discrepancy or insufficient evidence"})
    # No cooling computed from unmatched, uncorrected pixels.
    print(json.dumps({"status":"two_scan_diagnostic","corrected_grid_overlap":coverage,"scans":out,"quality_and_parallax_pending":True,
                      "parallax_gate":{"provisional_p90_limit_deg":.03,"minimum_samples":100,"checks":checks,
                                       "eligible_for_publication":False}},allow_nan=False,indent=2))
if __name__=="__main__":
    try: run()
    except Exception as e:
        print("Two-scan test failed:",type(e).__name__,str(e)[:500] if isinstance(e,ValueError) else "")
        raise SystemExit(1)
