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

def experimental_remap(area, xx, yy, valid, temp, height, projection, raw_flags):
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
    flags={}
    for name, grid in raw_flags.items():
        q=np.full_like(gt,np.nan)
        q.ravel()[key[choice]]=grid.ravel()[take][ok][inside][choice]
        flags[name]=q
    return {"source_native_pixels":int(take.size),"inside_target":int(key.size),
            "filled_target_pixels":int(choice.size),"target_fraction":float(choice.size/(NX*NY)),
            "collision_count":int(key.size-choice.size),
            "quality_validated":False,"eligible_for_publication":False,
            "method":"Satpy cloud height parallax; nearest native pixel to target centre; no interpolation"},gt,gh,flags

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
        raw_flags={}
        for k in ("quality_status","quality_overall_processing","quality_method","quality_rtm","quality_nwp_parameters","quality_MTG_parameters"):
            v=ds.variables[k]; a=sample(k)
            raw_flags[k]=a
            vals,counts=np.unique(a[valid&np.isfinite(a)],return_counts=True)
            qualities[k]={"attrs":{k:plain(v.getncattr(k)) for k in v.ncattrs()},"counts":{str(float(i)):int(n) for i,n in zip(vals,counts)}}
        def stats(a,mask):
            v=a[mask&np.isfinite(a)]
            return {"n":int(v.size),"min":float(v.min()),"median":float(np.median(v)),"max":float(v.max())} if v.size else {"n":0}
        remap,gt,gh,flags=experimental_remap(area,xx,yy,valid,temp,height,projection,raw_flags)
        return (gt,gh,flags),{"experimental_remap":remap,"geographic_fraction":float(geo.mean()),"retrieval_fraction":float(valid.mean()),"temperature_K":stats(temp,valid),"height_m":stats(height,valid),"parallax_delta_lat_deg":stats(dlat,valid),"parallax_delta_lon_deg":stats(dlon,valid),"projection":projection,"quality":qualities,"quality_validated":False,"parallax_applied":False,"parallax_audit":audit,"parallax_packing":packing}

def track_cloud_patches(current, previous, minutes, stride=4, min_support=20, min_corr=.90, min_margin=.04, centers=None):
    """Experimental bidirectional patch matching, never an alert or validation."""
    if not 5 <= minutes <= 20 or not 15 <= min_support <= 25 or not .85 <= min_corr <= 1 or not .02 <= min_margin <= .1:
        raise ValueError("unexpected scan interval")
    ct,ch=current[:2]; pt,ph=previous[:2]
    cf=current[2] if len(current)>2 else {}
    pf=previous[2] if len(previous)>2 else {}
    if not (ct.shape==ch.shape==pt.shape==ph.shape):
        raise ValueError("grid shape mismatch")
    ny,nx=ct.shape
    radius=2
    # Limit trial motions to a conservative 45 m/s and at most 8 grid cells.
    maxshift=8
    def best(a,b,ah,bh,y,x):
        if not (np.isfinite(a[y,x]) and np.isfinite(ah[y,x])):
            return None
        ap=a[y-2:y+3,x-2:x+3]
        hp=ah[y-2:y+3,x-2:x+3]
        if ap.shape!=(5,5) or np.isfinite(ap).sum()<min_support:
            return None
        candidates=[]
        lat=LAT0+STEP*y
        for dy in range(-maxshift,maxshift+1):
            for dx in range(-maxshift,maxshift+1):
                speed=np.hypot(dy*STEP*111195,dx*STEP*111195*np.cos(np.deg2rad(lat)))/(minutes*60)
                if speed>45: continue
                yy,xx=y+dy,x+dx
                if yy<radius or xx<radius or yy>=ny-radius or xx>=nx-radius: continue
                if not (np.isfinite(b[yy,xx]) and np.isfinite(bh[yy,xx])): continue
                bp=b[yy-2:yy+3,xx-2:xx+3]
                hq=bh[yy-2:yy+3,xx-2:xx+3]
                mask=np.isfinite(ap)&np.isfinite(bp)&np.isfinite(hp)&np.isfinite(hq)
                if mask.sum()<min_support: continue
                u=ap[mask].astype(float); v=bp[mask].astype(float)
                du=u-u.mean(); dv=v-v.mean()
                if du.std()<1.5 or dv.std()<1.5: continue
                corr=float(np.dot(du,dv)/np.sqrt(np.dot(du,du)*np.dot(dv,dv)))
                rmse=float(np.sqrt(np.mean((du-dv)**2)))
                if not np.isfinite(corr) or corr<.85 or rmse>4: continue
                candidates.append((corr,-rmse,dy,dx,float(np.median(v-u))*15/minutes,
                    float(np.median(hp[mask]-hq[mask]))/(minutes*60)))
        candidates.sort(reverse=True)
        if not candidates or candidates[0][0]<min_corr: return None
        if len(candidates)>1 and candidates[0][0]-candidates[1][0]<min_margin: return None
        return candidates[0]
    matches=[]; attempted=0; raw_code_groups={}; joint_locations=[]
    targets=((y,x) for y in range(radius,ny-radius,stride) for x in range(radius,nx-radius,stride)) if centers is None else sorted(set(centers))
    for y,x in targets:
        if not (radius<=y<ny-radius and radius<=x<nx-radius): continue
        if not np.isfinite(ct[y,x]): continue
        if np.isfinite(ct[y-2:y+3,x-2:x+3]).sum()<min_support: continue
        attempted+=1
        m=best(ct,pt,ch,ph,y,x)
        if m is None: continue
        corr,_,dy,dx,cooling,rise=m
        reverse=best(pt,ct,ph,ch,y+dy,x+dx)
        if reverse is None or reverse[2]!=-dy or reverse[3]!=-dx: continue
        matches.append((corr,cooling,rise,dx,dy))
        if cooling>=4 and rise>=1:
            joint_locations.append({"y":y,"x":x,"previous_y":y+dy,"previous_x":x+dx,
                "lat":float(LAT0+STEP*y),"lon":float(LON0+STEP*x),"cooling_K15":cooling,"height_change_m_s":rise,"correlation":corr})
        for name in sorted(cf.keys() & pf.keys()):
            c=cf[name][y,x]; p=pf[name][y+dy,x+dx]
            key=(str(int(c)) if np.isfinite(c) else 'missing')+'<-'+(str(int(p)) if np.isfinite(p) else 'missing')
            raw_code_groups.setdefault(name,{}).setdefault(key,[]).append((cooling,rise))
    def stats(x):
        return {"median":float(np.median(x)),"p90":float(np.percentile(x,90))} if len(x) else None
    a=np.asarray(matches,dtype=float).reshape(-1,5)
    groups={}
    for name, pairs in raw_code_groups.items():
        groups[name]={}
        for key, values in pairs.items():
            z=np.asarray(values)
            groups[name][key]={"n":len(z),"cooling_K_per_15min":stats(z[:,0]),
                "height_change_m_per_s":stats(z[:,1]),"joint_signals":int(((z[:,0]>=4)&(z[:,1]>=1)).sum())}
    return {"attempted_patches":attempted,"mutually_matched_patches":len(a),
            "cooling_K_per_15min":stats(a[:,1]),"top_height_change_m_per_s":stats(a[:,2]),
            "experimental_joint_signals":int(((a[:,1]>=4)&(a[:,2]>=1)).sum()),"joint_locations":joint_locations,
            "thresholds":{"cooling_K_per_15min":4,"top_height_change_m_per_s":1},
            "raw_quality_code_transitions":groups,"quality_code_semantics":"not validated; center pixel only; no quality inference",
            "sample_stride_cells":stride,"matching_config":{"min_support":min_support,"min_corr":min_corr,"min_margin":min_margin},"quality_validated":False,"eligible_for_publication":False,
            "note":"Patch-level diagnostic only; apparent cloud-top height change is not updraft speed; thresholds uncalibrated."}

def tracking_self_test():
    rng=np.random.default_rng(42)
    previous=rng.uniform(235,275,(17,17))
    current=np.full_like(previous,np.nan)
    current[1:,2:]=previous[:-1,:-2]-6
    ph=np.full_like(previous,4000.)
    ch=np.where(np.isfinite(current),4600.,np.nan)
    result=track_cloud_patches((current,ch),(previous,ph),10,stride=4)
    if result["mutually_matched_patches"]==0 or abs(result["cooling_K_per_15min"]["median"]-9)>1e-6 or abs(result["top_height_change_m_per_s"]["median"]-1)>1e-6:
        raise AssertionError("translated cooling/rising cloud self-test failed")
    empty=track_cloud_patches((current*0+250,ch),(ph*0+250,ph),10,stride=4)
    if empty["mutually_matched_patches"]!=0: raise AssertionError("ambiguous flat field accepted")
    return {"translated_cooling_rising":True,"flat_field_rejected":True}

def lightning_context(points, observation, feed, radius_km=20, window_minutes=15):
    """Positive-only optical lightning evidence. Missing is never clear sky."""
    from math import radians, sin, cos, asin, sqrt
    def distance(a,b,c,d):
        p,q=radians(a),radians(c)
        h=sin((q-p)/2)**2+cos(p)*cos(q)*sin(radians(d-b)/2)**2
        return 6371*2*asin(sqrt(max(0,min(1,h))))
    def time(v):
        return dt.datetime.fromisoformat(v.replace("Z","+00:00")).timestamp()
    stamp=observation.timestamp()
    end=None
    area=None
    if isinstance(feed,dict) and feed.get("schema")==1 and feed.get("provider")=="EUMETSAT-MTG-LI-LFL" and feed.get("state")=="ready":
        try:
            end=time(feed["latest_product_end_utc"])
            area=feed["area_wsen"]
            retention=float(feed["retained_minutes"])
            if len(area)!=4 or not all(np.isfinite(area)) or not 0<retention<=1440 or not isinstance(feed.get("flashes"),list):
                end=None
        except (KeyError,ValueError,TypeError,AttributeError):
            end=None
    out=[]
    for p in points:
        result={"lat":p["lat"],"lon":p["lon"],"state":"unavailable","nearby_flashes":None}
        if end is not None:
            if not (area[0]<=p["lon"]<=area[2] and area[1]<=p["lat"]<=area[3]):
                result["state"]="outside_feed_area"
            elif not end-retention*60<=stamp<=end+60:
                result["state"]="outside_retained_period"
            else:
                found=[]
                for f in feed["flashes"]:
                    if not isinstance(f,dict): continue
                    lat,lon,ts=(f.get(k) for k in ("lat","lon","ts"))
                    if not all(isinstance(v,(int,float)) and not isinstance(v,bool) and np.isfinite(v) for v in (lat,lon,ts)): continue
                    if not (-90<=lat<=90 and -180<=lon<=180): continue
                    if stamp-window_minutes*60<=ts<=min(stamp,end) and distance(p["lat"],p["lon"],lat,lon)<=radius_km:
                        found.append(f)
                result["nearby_flashes"]=len({f.get("id") for f in found if isinstance(f.get("id"),str)})
                result["state"]="prior_optical_lightning_detected" if found else "no_flash_in_snapshot_not_verified_absence"
                result["truncated"]=bool(feed.get("truncated"))
        out.append(result)
    return {"source":"EUMETSAT MTG-LI LFL","radius_km":radius_km,"lookback_minutes":window_minutes,
            "feed_end_utc":feed.get("latest_product_end_utc") if end is not None else None,
            "candidates":out,"eligible_for_publication":False,
            "note":"Positive matches only; coverage and collection continuity unverified; no ground strike claim."}

def load_lightning_snapshot():
    from urllib.request import urlopen
    try:
        with urlopen("https://raw.githubusercontent.com/almet27/kfs-meteo-cartes/main/foudre-li/flash-points.json",timeout=12) as stream:
            raw=stream.read(3000001)
        if len(raw)>3000000: return None
        return json.loads(raw)
    except Exception:
        return None

def lightning_self_test():
    t=dt.datetime(2026,12,10,17,40,tzinfo=UTC)
    points=[{"lat":48.,"lon":2.}]
    feed={"schema":1,"provider":"EUMETSAT-MTG-LI-LFL","state":"ready","latest_product_end_utc":iso(t),
          "area_wsen":[-7.5,40.5,10,52],"retained_minutes":120,
          "flashes":[{"id":"prior","lat":48.01,"lon":2.,"ts":t.timestamp()-60},
                     {"id":"future","lat":48.01,"lon":2.,"ts":t.timestamp()+60}]}
    hit=lightning_context(points,t,feed)["candidates"][0]
    assert hit["state"]=="prior_optical_lightning_detected" and hit["nearby_flashes"]==1
    feed["flashes"]=[feed["flashes"][1]]
    assert lightning_context(points,t,feed)["candidates"][0]["state"]=="no_flash_in_snapshot_not_verified_absence"
    assert lightning_context(points,t,None)["candidates"][0]["state"]=="unavailable"
    assert lightning_context(points,t+dt.timedelta(hours=3),feed)["candidates"][0]["state"]=="outside_retained_period"
    return True

def arome_context(points, observation, get_json, radius_km=15):
    """Match the existing KFS ARÔME initiation grid; diagnostic only."""
    import re
    from math import radians, sin, cos, asin, sqrt
    def parse(v):
        return dt.datetime.fromisoformat(v.replace("Z","+00:00"))
    def distance(lat,lon,a,b):
        p,q=radians(lat),radians(a)
        h=sin((q-p)/2)**2+cos(p)*cos(q)*sin(radians(b-lon)/2)**2
        return 6371*2*asin(sqrt(max(0,min(1,h))))
    result={"source":"KFS ARÔME initiation","state":"unavailable","radius_km":radius_km,
            "eligible_for_publication":False,"candidates":[]}
    try:
        m=get_json("manifest.json")
        if m["schema"]!=1 or m["resolution_degrees"]!=.05 or m["bounds"]!=[-6,10,41,52]: return result
        run=parse(m["run_utc"])
        if not dt.timedelta(0)<=observation-run<=dt.timedelta(hours=12): 
            result["state"]="run_not_valid_at_observation"
            return result
        frames=[]
        for f in m["frames"]:
            if not re.fullmatch(r"init-\d{10}-h\d{2}\.json",f["file"]): continue
            valid=parse(f["valid_utc"])
            if valid>=run and abs((valid-observation).total_seconds())<=1800:
                frames.append((abs((valid-observation).total_seconds()),valid,f["file"]))
        if not frames:
            result["state"]="no_nearby_validity"
            return result
        _,valid,file=min(frames)
        d=get_json(file)
        if d["schema"]!=1 or d["run_utc"]!=m["run_utc"] or parse(d["valid_utc"])!=valid or not .8<=d["coverage"]<=1: return result
        cells=d["cells"]
        if not isinstance(cells,list) or len(cells)>70400: return result
        for c in cells:
            if not isinstance(c,list) or len(c)!=3 or any(type(v) is not int for v in c) or not (0<=c[0]<320 and 0<=c[1]<220 and c[2] in (1,2)): return result
        result.update(state="ready",run_utc=m["run_utc"],valid_utc=d["valid_utc"],
                      validity_offset_minutes=(valid-observation).total_seconds()/60,
                      grid_coverage=d["coverage"],model_candidate_cells=len(cells))
        for p in points:
            lat,lon=p["lat"],p["lon"]
            row={"lat":lat,"lon":lon,"model_level":None}
            if not (-6<=lon<10 and 41<lat<=52):
                row["state"]="outside_model_domain"
            else:
                # Generator groups five 0.01-degree samples per axis.
                # Locate each block at its sample center, not its NW corner.
                nearby=[c[2] for c in cells if abs(51.98-c[1]*.05-lat)<.2 and abs(-5.98+c[0]*.05-lon)<.3
                        and distance(lat,lon,51.98-c[1]*.05,-5.98+c[0]*.05)<=radius_km]
                row.update(state="model_support_detected" if nearby else "no_model_candidate_nearby_not_no_risk",
                           model_level=max(nearby) if nearby else None,nearby_model_cells=len(nearby))
            result["candidates"].append(row)
        return result
    except Exception as exc:
        result["state"]="unavailable"
        result["error_type"]=type(exc).__name__
        return result

def load_arome_json(file):
    from urllib.request import urlopen
    with urlopen("https://github.com/almet27/kfs-meteo-cartes/releases/download/arome-initiation/"+file,timeout=12) as stream:
        raw=stream.read(2000001)
    if len(raw)>2000000: raise ValueError("model snapshot too large")
    return json.loads(raw)

def arome_self_test():
    t=dt.datetime(2026,12,10,17,40,tzinfo=UTC)
    run="2026-12-10T12:00:00Z"; valid="2026-12-10T18:00:00Z"
    file="init-2026121012-h06.json"
    manifest={"schema":1,"resolution_degrees":.05,"bounds":[-6,10,41,52],
              "run_utc":run,"frames":[{"valid_utc":valid,"file":file}]}
    frame={"schema":1,"run_utc":run,"valid_utc":valid,"coverage":.95,"cells":[[160,80,2]]}
    get=lambda f: manifest if f=="manifest.json" else frame
    result=arome_context([{"lat":48.,"lon":2.},{"lat":46.,"lon":2.}],t,get)
    assert result["state"]=="ready" and result["candidates"][0]["model_level"]==2
    assert result["candidates"][1]["model_level"] is None
    # Sub-kilometre query distinguishes the block center from its NW corner.
    assert arome_context([{"lat":47.98,"lon":2.02}],t,get,radius_km=.5)["candidates"][0]["model_level"]==2
    assert arome_context([{"lat":48.,"lon":2.}],t,get,radius_km=.5)["candidates"][0]["model_level"] is None
    assert arome_context([],t-dt.timedelta(hours=8),get)["state"]=="run_not_valid_at_observation"
    frame["coverage"]=.5
    assert arome_context([],t,get)["state"]=="unavailable"
    return True

def radar_context(points, observation, load, radius_km=15, min_quality=50):
    """Read-only, past-only ACRR diagnostic; no precipitation absence claim."""
    result={"source":"Météo-France ACRR 500m (KFS sampled grid)","state":"unavailable",
            "radius_km":radius_km,"minimum_quality_provisional":min_quality,
            "eligible_for_publication":False,"candidates":[]}
    end=observation.replace(minute=observation.minute//5*5,second=0,microsecond=0)
    for lag in (0,5,10):
        stamp=end-dt.timedelta(minutes=lag)
        try:
            d=load(stamp)
            if d is None: continue
            scalar=lambda k: d[k].item()
            valid=dt.datetime.fromisoformat(scalar("valid_utc").replace("Z","+00:00"))
            if (scalar("schema"),scalar("source"),scalar("unit"),scalar("interval_minutes"))!=(1,"Météo-France ACRR 500m","mm",5): continue
            if valid!=stamp or not 0<=(observation-valid).total_seconds()<=600: continue
            lon,lat,mm,q,c=(np.asarray(d[k]) for k in ("lon","lat","values","quality","coverage"))
            if any(a.shape!=(276,401) for a in (lon,lat,mm,q,c)): continue
            if not (np.allclose(lon,np.linspace(-6,10,401)[None,:],atol=1e-5,rtol=0) and np.allclose(lat,np.linspace(52,41,276)[:,None],atol=1e-5,rtol=0)): continue
            if c.dtype!=np.bool_ or not np.issubdtype(q.dtype,np.integer): continue
            good=c&np.isfinite(mm)&(mm>=0)&(q>=min_quality)&(q<=100)
            if not np.any(good): continue
        except Exception:
            continue
        result.update(state="ready",valid_utc=iso(valid),age_minutes=(observation-valid).total_seconds()/60,
                      interval_minutes=5,sampled_grid_degrees=.04,domain_good_fraction=float(good.mean()))
        for p in points:
            a,b=p["lat"],p["lon"]
            row={"lat":a,"lon":b,"state":"outside_grid","peak_mm_5min":None}
            if 41<=a<=52 and -6<=b<=10:
                # Spherical distance on the sampled grid, not native 500 m cells.
                h=np.sin(np.radians(lat-a)/2)**2+np.cos(np.radians(a))*np.cos(np.radians(lat))*np.sin(np.radians(lon-b)/2)**2
                near=2*6371*np.arcsin(np.sqrt(np.clip(h,0,1)))<=radius_km
                accepted=near&good
                count=int(near.sum())
                fraction=float(accepted.sum()/count) if count else 0.
                row.update(state="insufficient_local_coverage",sample_count=count,good_fraction=fraction)
                if fraction>=.8 and 41+radius_km/110<=a<=52-radius_km/110 and -6+radius_km/(110*np.cos(np.radians(a)))<=b<=10-radius_km/(110*np.cos(np.radians(a))):
                    peak=float(mm[accepted].max())
                    row.update(state="prior_precipitation_detected" if peak>0 else "no_precipitation_in_sample_not_verified_absence",
                               peak_mm_5min=peak,peak_mm_h_equivalent=peak*12)
            result["candidates"].append(row)
        return result
    return result

def load_radar_npz(stamp):
    from urllib.request import urlopen
    import io
    name=stamp.strftime("%Y%m%d%H%M")
    with urlopen("https://github.com/almet27/kfs-meteo-cartes/releases/download/mf-radar-hd/radar-"+name+".npz",timeout=8) as stream:
        raw=stream.read(2000001)
    if len(raw)>2000000: raise ValueError("radar snapshot too large")
    with np.load(io.BytesIO(raw),allow_pickle=False) as data:
        return {k:data[k] for k in ("schema","source","unit","interval_minutes","valid_utc","lon","lat","values","quality","coverage")}

def radar_self_test():
    t=dt.datetime(2026,12,10,17,40,tzinfo=UTC)
    lon,lat=np.meshgrid(np.linspace(-6,10,401),np.linspace(52,41,276))
    mm=np.zeros(lon.shape); mm[100,200]=.5
    d=dict(schema=np.array(1),source=np.array("Météo-France ACRR 500m"),unit=np.array("mm"),
           interval_minutes=np.array(5),valid_utc=np.array(iso(t)),lon=lon,lat=lat,values=mm,
           quality=np.full(lon.shape,90,dtype=np.uint8),coverage=np.ones(lon.shape,dtype=bool))
    points=[{"lat":48.,"lon":2.}]
    get=lambda stamp: d if stamp==t else None
    assert radar_context(points,t,get)["candidates"][0]["peak_mm_5min"]==.5
    assert radar_context([{"lat":46.,"lon":2.}],t,get)["candidates"][0]["state"]=="no_precipitation_in_sample_not_verified_absence"
    assert radar_context(points,t-dt.timedelta(minutes=1),get)["state"]=="unavailable"
    assert radar_context(points,t+dt.timedelta(minutes=11),get)["state"]=="unavailable"
    d["quality"][:]=0
    assert radar_context(points,t,get)["state"]=="unavailable"
    return True

def station_context(points, observation, feed, radius_km=20, max_age_minutes=30):
    """Observed station context, not a forecast or proof of convective onset."""
    result={"source":"Météo-France KFS Live stations","state":"unavailable",
            "radius_km":radius_km,"max_age_minutes":max_age_minutes,
            "rain_interval_minutes":6,"eligible_for_publication":False,"candidates":[]}
    if not isinstance(feed,dict) or feed.get("schema")!=1: return result
    def parse(v):
        t=dt.datetime.fromisoformat(v.replace("Z","+00:00"))
        if t.tzinfo is None: raise ValueError("naive timestamp")
        return t
    def number(v,lo,hi):
        return isinstance(v,(int,float)) and not isinstance(v,bool) and np.isfinite(v) and lo<=v<=hi
    try:
        generated=parse(feed["generated_utc"])
        if generated<observation-dt.timedelta(minutes=max_age_minutes):
            result["state"]="stale_snapshot"
            return result
    except (KeyError,ValueError,TypeError,AttributeError): return result
    rows=[]
    specs=(("web_weather","web_weather_schema",9),("web_nowcast","web_nowcast_schema",8))
    for key,schema,n in specs:
        raw=feed.get(key)
        if feed.get(schema)!=1 or not isinstance(raw,list) or len(raw)>10000: continue
        for r in raw:
            if not isinstance(r,list) or len(r)!=n or not number(r[0],-180,180) or not number(r[1],-90,90): continue
            try: t=parse(r[2])
            except (ValueError,TypeError,AttributeError): continue
            age=(observation-t).total_seconds()/60
            if not 0<=age<=max_age_minutes or t>generated: continue
            if key=="web_weather":
                if not isinstance(r[8],(str,int)) or isinstance(r[8],bool) or not number(r[3],0,100): continue
                vals={"rain_mm_6min":r[3],"station_id":str(r[8])}
            else:
                vals={k:v for k,v,lo,hi in (("temperature_c",r[4],-55,55),("dewpoint_c",r[5],-80,55),("humidity_pct",r[6],0,100),("wind_kmh",r[7],0,250)) if number(v,lo,hi)}
                if not vals: continue
            rows.append({"lon":r[0],"lat":r[1],"observation_utc":iso(t),"age_minutes":age,**vals})
    if not rows:
        result["state"]="no_time_matched_measurements"
        return result
    result.update(state="ready",generated_utc=iso(generated),eligible_rows=len(rows))
    def dist(a,b,c,d):
        p,q=np.radians([a,c])
        h=np.sin((q-p)/2)**2+np.cos(p)*np.cos(q)*np.sin(np.radians(d-b)/2)**2
        return float(2*6371*np.arcsin(np.sqrt(np.clip(h,0,1))))
    for p in points:
        nearby=[]
        for row in rows:
            km=dist(p["lat"],p["lon"],row["lat"],row["lon"])
            if km<=radius_km: nearby.append({**row,"distance_km":round(km,2)})
        gauges={}
        for row in nearby:
            if "rain_mm_6min" not in row: continue
            sid=row["station_id"]
            if sid not in gauges or row["age_minutes"]<gauges[sid]["age_minutes"]: gauges[sid]=row
        wet=[row for row in gauges.values() if row["rain_mm_6min"]>0]
        env=[row for row in nearby if "station_id" not in row]
        result["candidates"].append({"lat":p["lat"],"lon":p["lon"],
            "state":"prior_gauge_precipitation_detected" if wet else "no_wet_gauge_in_sample_not_verified_absence" if gauges else "no_nearby_gauge",
            "nearby_gauges":len(gauges),"wet_gauges":len(wet),
            "max_rain_mm_6min":max((r["rain_mm_6min"] for r in gauges.values()),default=None),
            "nearest_gauges":sorted(gauges.values(),key=lambda r:r["distance_km"])[:5],
            "nearest_environment":sorted(env,key=lambda r:r["distance_km"])[:5]})
    return result

def load_station_snapshot():
    from urllib.request import urlopen
    try:
        with urlopen("https://raw.githubusercontent.com/almet27/kfs-meteo-cartes/kfs-live-stations-snapshot/live-temperatures.json",timeout=12) as stream:
            raw=stream.read(4000001)
        if len(raw)>4000000: return None
        return json.loads(raw)
    except Exception:
        return None

def station_self_test():
    t=dt.datetime(2026,12,10,17,40,tzinfo=UTC)
    ts=iso(t-dt.timedelta(minutes=4))
    points=[{"lat":48.,"lon":2.}]
    feed={"schema":1,"generated_utc":iso(t),"web_weather_schema":1,"web_nowcast_schema":1,
          "web_weather":[[2.,48.,ts,.4,None,None,None,None,"wet"],
                         [2.,48.,iso(t+dt.timedelta(minutes=2)),99,None,None,None,None,"future"],
                         [2.,48.,ts,None,None,None,None,None,"missing"],
                         [2.,48.,iso(t-dt.timedelta(minutes=60)),90,None,None,None,None,"old"]],
          "web_nowcast":[[2.,48.,ts,100,12,10,85,8]]}
    hit=station_context(points,t,feed)["candidates"][0]
    assert hit["nearby_gauges"]==1 and hit["wet_gauges"]==1 and hit["max_rain_mm_6min"]==.4
    assert hit["nearest_environment"][0]["humidity_pct"]==85
    assert station_context(points,t+dt.timedelta(hours=1),feed)["state"]=="stale_snapshot"
    assert station_context([{"lat":45.,"lon":2.}],t,feed)["candidates"][0]["state"]=="no_nearby_gauge"
    feed["web_weather"][0][3]=0
    assert station_context(points,t,feed)["candidates"][0]["state"]=="no_wet_gauge_in_sample_not_verified_absence"
    return True

def prospective_candidates(points, persistence, radar, lightning, stations, arome, observation, issued):
    """Freeze experimental hypotheses before any future-outcome lookup."""
    if issued<observation: raise ValueError("decision precedes observation")
    from hashlib import sha256
    persistent={(z["latest"]["y"],z["latest"]["x"]) for z in persistence["tracks"]}
    def match(context,p):
        rows=[r for r in context.get("candidates",[]) if r.get("lat")==p["lat"] and r.get("lon")==p["lon"]]
        return rows[0] if len(rows)==1 else {"state":context.get("state","unavailable")}
    rows=[]
    for p in points:
        r,l,s,a=(match(c,p) for c in (radar,lightning,stations,arome))
        evidence=[]
        if r.get("state")=="prior_precipitation_detected": evidence.append("radar_rain")
        if s.get("state")=="prior_gauge_precipitation_detected": evidence.append("gauge_rain")
        if l.get("state")=="prior_optical_lightning_detected": evidence.append("optical_lightning")
        stable=(p["y"],p["x"]) in persistent
        classification=("existing_activity_nearby" if evidence else
            "unconfirmed_persistent_growth" if stable else "unconfirmed_two_scan_growth")
        key=f'{iso(observation)}|{p["y"]}|{p["x"]}'
        rows.append({"candidate_id":sha256(key.encode()).hexdigest()[:24],
            "observation_utc":iso(observation),"issued_utc":iso(issued),
            "processing_delay_minutes":(issued-observation).total_seconds()/60,
            "verification_end_utc":iso(issued+dt.timedelta(minutes=60)),
            "lat":p["lat"],"lon":p["lon"],"persistent":stable,"classification":classification,
            "prior_positive_evidence":evidence,"radar_state":r["state"],
            "lightning_state":l["state"],"station_state":s["state"],"arome_state":a["state"],
            "cooling_K15":p["cooling_K15"],"height_change_m_s":p["height_change_m_s"],
            "previous_grid_y":p["previous_y"],"previous_grid_x":p["previous_x"],
            "grid_y":p["y"],"grid_x":p["x"],"verified_outcome":None,
            "operational_lead_minutes":None,"eligible_for_publication":False})
    return {"schema":1,"state":"awaiting_future_observations","candidates":rows,
            "observation_utc":iso(observation),"issued_utc":iso(issued),
            "verification_horizon_minutes_provisional":60,
            "note":"Patch hypotheses only; nearby rain is not proof of an existing thunderstorm. Absence of positive evidence is not a dry baseline. No false alarm or lead-time score without independent time-continuous observations, association and deduplication.",
            "eligible_for_publication":False}

def prospective_self_test():
    t=dt.datetime(2026,12,10,17,40,tzinfo=UTC)
    p={"lat":48.,"lon":2.,"x":10,"y":10,"previous_x":9,"previous_y":9,"cooling_K15":5.,"height_change_m_s":1.2}
    wet={"state":"ready","candidates":[{"lat":48.,"lon":2.,"state":"prior_precipitation_detected"}]}
    unknown={"state":"unavailable"}
    persistence={"tracks":[{"latest":p}]}
    issued=t+dt.timedelta(minutes=12)
    a=prospective_candidates([p],persistence,wet,unknown,unknown,unknown,t,issued)["candidates"][0]
    assert a["classification"]=="existing_activity_nearby" and a["processing_delay_minutes"]==12
    assert a["operational_lead_minutes"] is None and a["verified_outcome"] is None
    assert a["verification_end_utc"]==iso(issued+dt.timedelta(hours=1))
    b=prospective_candidates([p],persistence,unknown,unknown,unknown,unknown,t,issued)["candidates"][0]
    assert b["classification"]=="unconfirmed_persistent_growth" and b["candidate_id"]==a["candidate_id"]
    assert prospective_candidates([p],{"tracks":[]},unknown,unknown,unknown,unknown,t,issued)["candidates"][0]["classification"]=="unconfirmed_two_scan_growth"
    return True

def verify_future_radar(hypothesis, load, as_of, threshold_mm=.1):
    """Retrospective fixed-neighborhood evidence; NOT verified storm onset or skill."""
    if hypothesis.get("schema")!=1 or hypothesis.get("eligible_for_publication") is not False:
        raise ValueError("invalid frozen hypothesis")
    def stamp(v):
        d=dt.datetime.fromisoformat(v.replace("Z","+00:00"))
        if d.tzinfo is None: raise ValueError("naive timestamp")
        return d.astimezone(UTC)
    issued=stamp(hypothesis["issued_utc"])
    end=issued+dt.timedelta(minutes=60)
    out={"schema":1,"state":"window_open","issued_utc":iso(issued),"window_end_utc":iso(end),
         "threshold_mm_5min_provisional":threshold_mm,"radius_km":15,"candidates":[],
         "eligible_for_publication":False,"note":"Fixed-neighborhood rainfall evidence only; no storm association, onset or false-alarm claims."}
    if as_of<end+dt.timedelta(minutes=15): return out
    out["state"]="diagnostic_complete"
    candidates=hypothesis["candidates"]
    if not isinstance(candidates,list) or len(candidates)>2000: raise ValueError("invalid candidates")
    active=[p for p in candidates if p["classification"]!="existing_activity_nearby"]
    if any(stamp(p["issued_utc"])!=issued or stamp(p["verification_end_utc"])!=end for p in candidates):
        raise ValueError("candidate timestamp mismatch")
    # Only complete five-minute accumulation intervals after actual issue time.
    first=issued.replace(minute=issued.minute//5*5,second=0,microsecond=0)
    if first<issued: first+=dt.timedelta(minutes=5)
    first+=dt.timedelta(minutes=5)
    times=[]
    while first<=end:
        times.append(first);first+=dt.timedelta(minutes=5)
    evidence={p["candidate_id"]:[] for p in active}
    for t in times if active else []:
        try:
            d=load(t)
        except Exception:
            d=None
        # Use exactly the requested timestamp. Never substitute an earlier frame.
        ctx=radar_context(active,t,lambda s: d if s==t else None)
        rows={(r["lat"],r["lon"]):r for r in ctx["candidates"]} if ctx["state"]=="ready" else {}
        for p in active:
            r=rows.get((p["lat"],p["lon"]),{})
            v=r.get("peak_mm_5min")
            evidence[p["candidate_id"]].append({"valid_utc":iso(t),"peak_mm_5min":v})
    for p in candidates:
        row={"candidate_id":p["candidate_id"],"classification":p["classification"],
             "state":"excluded_prior_activity","expected_frames":len(times),"usable_frames":0,
             "first_observed_positive_end_utc":None,"minutes_after_issue_to_positive_end":None,
             "operational_lead_minutes":None,"verified_outcome":None}
        if p["classification"]!="existing_activity_nearby":
            frames=evidence[p["candidate_id"]]
            usable=[r for r in frames if r["peak_mm_5min"] is not None]
            hits=[r for r in usable if r["peak_mm_5min"]>=threshold_mm]
            row.update(usable_frames=len(usable),frames=frames,
                state="future_nearby_rain_detected" if hits else "incomplete_radar_coverage" if len(usable)<len(times) else "no_threshold_hit_in_samples_not_verified_false_alarm")
            if hits:
                t=stamp(hits[0]["valid_utc"])
                row.update(first_observed_positive_end_utc=iso(t),
                           minutes_after_issue_to_positive_end=(t-issued).total_seconds()/60)
        out["candidates"].append(row)
    return out

def future_radar_self_test():
    t=dt.datetime(2026,12,10,17,42,tzinfo=UTC)
    lon,lat=np.meshgrid(np.linspace(-6,10,401),np.linspace(52,41,276))
    mm=np.zeros(lon.shape); mm[100,200]=.5
    p={"candidate_id":"test","lat":48.,"lon":2.,"issued_utc":iso(t),
       "verification_end_utc":iso(t+dt.timedelta(hours=1)),"classification":"unconfirmed_two_scan_growth"}
    h={"schema":1,"eligible_for_publication":False,"issued_utc":iso(t),"candidates":[p]}
    def get(s):
        return dict(schema=np.array(1),source=np.array("Météo-France ACRR 500m"),unit=np.array("mm"),
            interval_minutes=np.array(5),valid_utc=np.array(iso(s)),lon=lon,lat=lat,values=mm,
            quality=np.full(lon.shape,90,dtype=np.uint8),coverage=np.ones(lon.shape,dtype=bool))
    assert verify_future_radar(h,get,t)["state"]=="window_open"
    row=verify_future_radar(h,get,t+dt.timedelta(minutes=75))["candidates"][0]
    assert row["minutes_after_issue_to_positive_end"]==8 and row["operational_lead_minutes"] is None
    row=verify_future_radar(h,lambda s:None,t+dt.timedelta(minutes=75))["candidates"][0]
    assert row["state"]=="incomplete_radar_coverage"
    p["classification"]="existing_activity_nearby"
    assert verify_future_radar(h,lambda s:None,t+dt.timedelta(minutes=75))["candidates"][0]["state"]=="excluded_prior_activity"
    return True

def run():
    future_test=future_radar_self_test()
    prospective_test=prospective_self_test()
    station_test=station_self_test()
    radar_test=radar_self_test()
    arome_test=arome_self_test()
    synthetic=tracking_self_test()
    lightning_test=lightning_self_test()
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
    middle=max(older)
    earliest=[v for v in candidates if dt.timedelta(minutes=5)<=middle-v<=dt.timedelta(minutes=20)]
    if not earliest: raise RuntimeError("third consecutive observation unavailable")
    first=max(earliest)
    out=[]
    corrected=[]
    for stamp in (first,middle,t):
        with tempfile.TemporaryDirectory() as tmp:
            fields,summary=decode(get_product(candidates[stamp],Path(tmp)))
            corrected.append(fields)
        summary["observation_utc"]=iso(stamp)
        out.append(summary)
    overlap=np.isfinite(corrected[1][0])&np.isfinite(corrected[2][0])
    # Report coverage only. Same-grid differences are not cloud motion tracking.
    coverage={"common_pixels":int(overlap.sum()),"common_fraction":float(overlap.mean()),
              "motion_tracking_applied":False,"cooling_computed":False}
    minutes=(t-middle).total_seconds()/60
    tracking=track_cloud_patches(corrected[2],corrected[1],minutes)
    selected=track_cloud_patches(corrected[2],corrected[1],minutes,min_support=16)
    # Follow joint candidates backwards from their exact matched center, not a coarse grid.
    centers=[(z['previous_y'],z['previous_x']) for z in selected['joint_locations']]
    earlier=track_cloud_patches(corrected[1],corrected[0],(middle-first).total_seconds()/60,min_support=16,centers=centers)
    lookup={(z['y'],z['x']):z for z in earlier['joint_locations']}
    persistent=[{'latest':z,'earlier':lookup[(z['previous_y'],z['previous_x'])]} for z in selected['joint_locations'] if (z['previous_y'],z['previous_x']) in lookup]
    persistence={'intervals_minutes':[(middle-first).total_seconds()/60,minutes],
                 'latest_joint_candidates':len(centers),'earlier_matched':earlier['mutually_matched_patches'],
                 'persistent_joint_candidates':len(persistent),'tracks':persistent,
                 'quality_validated':False,'eligible_for_publication':False}
    sensitivity={'baseline':tracking,'support_16':selected}
    lightning=lightning_context(selected['joint_locations'],t,load_lightning_snapshot())
    arome=arome_context(selected['joint_locations'],t,load_arome_json)
    radar=radar_context(selected['joint_locations'],t,load_radar_npz)
    stations=station_context(selected['joint_locations'],t,load_station_snapshot())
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
    prospective=prospective_candidates(selected['joint_locations'],persistence,radar,lightning,stations,arome,t,dt.datetime.now(UTC))
    # No cooling computed from unmatched, uncorrected pixels.
    print(json.dumps({"status":"three_scan_persistence_diagnostic","corrected_grid_overlap":coverage,"tracking_self_test":synthetic,"experimental_tracking":tracking,"matching_sensitivity":sensitivity,"three_scan_persistence":persistence,"lightning_self_test":lightning_test,"lightning_context":lightning,"arome_self_test":arome_test,"arome_context":arome,"radar_self_test":radar_test,"radar_context":radar,"station_self_test":station_test,"station_context":stations,"future_radar_self_test":future_test,"prospective_self_test":prospective_test,"prospective_candidates":prospective,"scans":out,"quality_and_parallax_pending":True,
                      "parallax_gate":{"provisional_p90_limit_deg":.03,"minimum_samples":100,"checks":checks,
                                       "eligible_for_publication":False}},allow_nan=False,indent=2))
if __name__=="__main__":
    import sys
    try:
        if len(sys.argv)==3 and sys.argv[1]=="--verify-record":
            record=json.loads(Path(sys.argv[2]).read_text())
            print(json.dumps(verify_future_radar(record["diagnostic"]["prospective_candidates"],load_radar_npz,dt.datetime.now(UTC)),indent=2,allow_nan=False))
        elif len(sys.argv)==1: run()
        else: raise ValueError("usage: test_mtg_ctth_two_scans.py [--verify-record diagnostic.json]")
    except Exception as e:
        print("Two-scan test failed:",type(e).__name__,str(e)[:500] if isinstance(e,ValueError) else "")
        raise SystemExit(1)
