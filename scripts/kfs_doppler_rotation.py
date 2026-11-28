"""Experimental single-radar azimuthal-shear candidate finder. Not a tornado warning.
No publication until orientation, velocity folding, coverage and historical cases are validated.
Input: 360x256 polar gates, azimuth clockwise, 1 deg and 1 km range sampling.
"""
import numpy as np

def candidates(velocity, reflectivity, elevation_deg, radar_alt_m):
    v=np.asarray(velocity,float); z=np.asarray(reflectivity,float)
    if v.shape!=(360,256) or z.shape!=v.shape:
        raise ValueError("unexpected polar geometry")
    if not (0<=elevation_deg<=3 and 0<=radar_alt_m<=2500):
        return []
    ranges=(np.arange(256)+.5)*1000
    # Effective 4/3-earth radius, beam centre above mean sea level, not AGL.
    er=6371000*4/3
    height=np.sqrt(ranges**2+er**2+2*ranges*er*np.sin(np.deg2rad(elevation_deg)))-er+radar_alt_m
    arc=np.maximum(1,ranges*np.deg2rad(1))
    # Use 3 radial gates and 3 rays on either side; do not interpolate missing data.
    # Conservative screening, not full dealiasing or an operational LLSD implementation.
    valid=np.isfinite(v)&np.isfinite(z)&(z>=20)&(np.abs(v)<55)
    vv=np.where(valid,v,np.nan)
    left=np.stack([np.roll(vv,k,axis=0) for k in (1,2)])
    right=np.stack([np.roll(vv,-k,axis=0) for k in (1,2)])
    l=(left[0]+left[1])/2; r=(right[0]+right[1])/2
    dv=r-l; shear=dv/(3*arc[None,:])
    # Reject suspected velocity folds and demand neighbouring radial gate support.
    mask=np.isfinite(shear)&(np.abs(dv)>=15)&(np.abs(dv)<=45)&(np.abs(shear)>=.006)&(l*r<0)
    mask &= (ranges[None,:]>=10000)&(ranges[None,:]<=85000)&(height[None,:]<=2500)
    mask &= valid
    coherent=mask & np.roll(mask,1,axis=1) & np.roll(mask,-1,axis=1)
    coherent &= (np.sign(dv)==np.sign(np.roll(dv,1,axis=1))) & (np.sign(dv)==np.sign(np.roll(dv,-1,axis=1)))
    ys,xs=np.where(coherent)
    order=np.argsort(-np.abs(shear[ys,xs])); result=[]
    for i in order:
        a=int(ys[i]); g=int(xs[i]); distance=float(ranges[g])
        if any(np.hypot((min(abs(a-p["ray"]),360-abs(a-p["ray"])))*distance*np.pi/180, distance-p["range_m"])<6000 for p in result):continue
        result.append(dict(ray=a,gate=g,range_m=distance,beam_msl_m=round(float(height[g])),azimuthal_shear_s1=round(float(shear[a,g]),5),delta_v_mps=round(float(abs(dv[a,g])),2),reflectivity_dbz=round(float(z[a,g]),1)))
        if len(result)>=30:break
    return result

def self_test():
    v=np.full((360,256),np.nan);z=np.full_like(v,35)
    v[98:100,29:34]=-12; v[100,29:34]=0; v[101:103,29:34]=12
    assert candidates(v,z,.5,100),"coherent couplet missed"
    assert not candidates(v,np.zeros_like(v),.5,100),"clear air"
    assert not candidates(np.full_like(v,10),z,.5,100),"uniform wind"
    bad=v.copy();bad[101:103,29:34]=59
    assert not candidates(bad,z,.5,100),"clipped/fold suspect"
    narrow=v.copy();narrow[:,30:]=np.nan
    assert not candidates(narrow,z,.5,100),"isolated gate"
    assert not candidates(v,z,7,100),"high elevation"
    print("6 synthetic screening tests passed")
if __name__=="__main__":self_test()


def project_candidate(p,lon,lat,elevation_deg):
    """Provisional north-clockwise geodesic; orientation must be independently checked."""
    from pyproj import Geod
    ground=p["range_m"]*np.cos(np.deg2rad(elevation_deg))
    x,y,_=Geod(ellps="WGS84").fwd(lon,lat,p["ray"],ground)
    return {**p,"lon":round(x,5),"lat":round(y,5)}

def track_candidates(reports):
    """Link same-radar, same-elevation candidates from distinct times only."""
    from datetime import datetime
    from pyproj import Geod
    geod=Geod(ellps="WGS84"); tracks=[]
    for a in reports:
        for b in reports:
            if a["station"]!=b["station"] or a["sweep"]!=b["sweep"]:continue
            dt=(datetime.fromisoformat(b["scan_time_utc"])-datetime.fromisoformat(a["scan_time_utc"])).total_seconds()
            if not 180<=dt<=720 or abs(a["elevation_deg"]-b["elevation_deg"])>.15:continue
            for q in b["candidate_coordinates_provisional"]:
                matches=[]
                for p in a["candidate_coordinates_provisional"]:
                    if p["azimuthal_shear_s1"]*q["azimuthal_shear_s1"]<=0:continue
                    _,_,m=geod.inv(p["lon"],p["lat"],q["lon"],q["lat"])
                    if m<=min(18000,3000+dt*30):matches.append((m,p))
                if matches:
                    m,p=min(matches,key=lambda x:x[0])
                    tracks.append({"station":b["station"],"sweep":b["sweep"],"observed_utc":b["scan_time_utc"],"previous_utc":a["scan_time_utc"],"scan_count":2,"displacement_m":round(m),"candidate":q,"publication_allowed":False})
    return tracks

def geo_self_test():
    from pyproj import Geod
    g=Geod(ellps="WGS84")
    for ray in (0,90,180,270):
        p={"ray":ray,"range_m":30000}
        q=project_candidate(p,0,48,0)
        bearing,_,distance=g.inv(0,48,q["lon"],q["lat"])
        assert abs(distance-30000)<2
        assert abs((bearing-ray+180)%360-180)<.01
    a={"station":"pilot","sweep":"A","elevation_deg":.5,"scan_time_utc":"2026-01-01T12:00:00+00:00","candidate_coordinates_provisional":[{"lon":0,"lat":48,"azimuthal_shear_s1":.01}]}
    b={**a,"scan_time_utc":"2026-01-01T12:05:00+00:00"}
    assert len(track_candidates([a,b]))==1
    assert not track_candidates([a,{**b,"sweep":"B"}])
    assert not track_candidates([a,{**b,"scan_time_utc":a["scan_time_utc"]}])
    print("4 cardinal projection and 3 persistence tests passed")


def orientation_probe(z,lon,lat,elevation,reference):
    """Compare low-elevation PAG echo locations against independent MF ACRR mosaic.
    ACRR is not reflectivity: agreement is supporting evidence only.
    """
    from pyproj import Geod
    z=np.asarray(z,float)
    if z.shape!=(360,256) or not 0<=elevation<=1.5:return {"state":"not_eligible"}
    g=Geod(ellps="WGS84")
    az,rr=np.meshgrid(np.arange(0,360,2),np.arange(10,85,2),indexing="ij")
    target=z[az,rr]
    ground=(rr+.5)*1000*np.cos(np.deg2rad(elevation))
    scores=[]
    for sense in (1,-1):
        for offset in (0,90,180,270):
            bearing=(sense*az+offset)%360
            x,y,_=g.fwd(np.full(az.shape,lon),np.full(az.shape,lat),bearing,ground)
            mm,q=reference(x,y)
            good=np.isfinite(mm)&np.isfinite(target)&(q>=60)&(q<=100)
            wet=(target>=20)&good
            refwet=(mm>=.02)&good
            union=int((wet|refwet).sum());hits=int((wet&refwet).sum())
            if union<50 or good.sum()<250 or wet.sum()<30 or refwet.sum()<30:continue
            scores.append({"sense":sense,"offset_deg":offset,"jaccard":round(hits/union,4),"wet_union":union,"valid_gates":int(good.sum())})
    scores.sort(key=lambda p:p["jaccard"],reverse=True)
    support=len(scores)>=2 and scores[0]["sense"]==1 and scores[0]["offset_deg"]==0 and scores[0]["jaccard"]>=.3 and scores[0]["jaccard"]-scores[1]["jaccard"]>=.08
    return {"state":"orientation_supported" if support else "inconclusive","scores":scores,"publication_allowed":False}
