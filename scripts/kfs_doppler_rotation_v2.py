"""KFS Doppler V2 research-only. Never emits a validated/public rotation.
Motivation: Windshear Pomas report (24 Aug 2026), tables 6/7 pp39/42.
The report is retrospective and not independently peer reviewed. Synthetic
fixtures approximate published extrema, not the actual archived radar gates.
"""
import numpy as np
from kfs_doppler_rotation import candidates as v1

def candidates_v2(velocity,reflectivity,elevation_deg,radar_alt_m):
    v=np.asarray(velocity,float); z=np.asarray(reflectivity,float)
    if v.shape!=(360,256) or z.shape!=v.shape:raise ValueError("unexpected polar geometry")
    if not (0<=elevation_deg<=3 and 0<=radar_alt_m<=2500):return []
    ranges=(np.arange(256)+.5)*1000
    er=6371000*4/3
    height=np.sqrt(ranges**2+er**2+2*ranges*er*np.sin(np.deg2rad(elevation_deg)))-er+radar_alt_m
    arc=np.maximum(1,ranges*np.deg2rad(1))
    valid=np.isfinite(v)&np.isfinite(z)&(np.abs(v)<55)
    vv=np.where(valid,v,np.nan)
    zz=np.where(valid,z,np.nan)
    # Each lobe needs two adjacent rays with finite data, locally at least
    # 10 dBZ and no ray below 6 dBZ. Low echo is explicitly flagged.
    vl=np.stack([np.roll(vv,k,axis=0) for k in (1,2)])
    vr=np.stack([np.roll(vv,-k,axis=0) for k in (1,2)])
    zl=np.stack([np.roll(zz,k,axis=0) for k in (1,2)])
    zr=np.stack([np.roll(zz,-k,axis=0) for k in (1,2)])
    l=(vl[0]+vl[1])/2; r=(vr[0]+vr[1])/2
    dv=r-l; shear=dv/(3*arc[None,:])
    echo=(np.min(zl,axis=0)>=6)&(np.max(zl,axis=0)>=10)&(np.min(zr,axis=0)>=6)&(np.max(zr,axis=0)>=10)
    # Reject isolated within-lobe spikes; not a full Doppler dealiaser.
    stable=(np.abs(vl[0]-vl[1])<=12)&(np.abs(vr[0]-vr[1])<=12)&(vl[0]*vl[1]>0)&(vr[0]*vr[1]>0)
    mask=valid&echo&stable&np.isfinite(shear)&(np.abs(dv)>=15)&(np.abs(shear)>=.006)&(l*r<0)
    mask &= (ranges[None,:]>=10000)&(ranges[None,:]<=85000)&(height[None,:]<=2500)
    # Same sign on neighbouring range gates. Missing values never interpolated.
    coherent=mask & np.roll(mask,1,axis=1)&np.roll(mask,-1,axis=1)
    coherent &= (np.sign(dv)==np.sign(np.roll(dv,1,axis=1)))&(np.sign(dv)==np.sign(np.roll(dv,-1,axis=1)))
    ys,xs=np.where(coherent); order=np.argsort(-np.abs(shear[ys,xs])); result=[]
    for i in order:
        a=int(ys[i]);g=int(xs[i]);distance=float(ranges[g])
        if any(np.hypot(min(abs(a-p["ray"]),360-abs(a-p["ray"]))*distance*np.pi/180,distance-p["range_m"])<6000 for p in result):continue
        low=bool(min(np.min(zl[:,a,g]),np.min(zr[:,a,g]))<20)
        large=bool(abs(dv[a,g])>45)
        result.append(dict(ray=a,gate=g,range_m=distance,beam_msl_m=round(float(height[g])),azimuthal_shear_s1=round(float(shear[a,g]),5),delta_v_mps=round(float(abs(dv[a,g])),2),lobe_left_mps=round(float(l[a,g]),2),lobe_right_mps=round(float(r[a,g]),2),reflectivity_dbz=round(float(z[a,g]),1),low_echo=low,large_delta_review=large,folding_resolved=False,vertical_support=False,publication_allowed=False))
        if len(result)>=30:break
    return result

def vertical_support(reports):
    """Annotate candidates only when another elevation from same cycle
    shows a nearby same-sign couplet. Never infer full depth or dealiasing."""
    from pyproj import Geod
    from datetime import datetime
    geod=Geod(ellps="WGS84")
    for a in reports:
        for p in a.get("v2_coordinates",[]):
            levels=[]
            for b in reports:
                if a["station"]!=b["station"] or a["catalog_time"]!=b["catalog_time"]:continue
                gap=abs(a["elevation_deg"]-b["elevation_deg"])
                if not .19<=gap<=1.5:continue
                if abs((datetime.fromisoformat(a["scan_time_utc"])-datetime.fromisoformat(b["scan_time_utc"])).total_seconds())>300:continue
                for q in b.get("v2_coordinates",[]):
                    if p["azimuthal_shear_s1"]*q["azimuthal_shear_s1"]<=0:continue
                    _,_,d=geod.inv(p["lon"],p["lat"],q["lon"],q["lat"])
                    if d<=3000:
                        levels.append(b["elevation_deg"]);break
            p["support_elevations_deg"]=sorted(set(levels))
            p["vertical_support"]=bool(levels)
            p["review_priority"]="cross_elevation" if levels else "single_elevation"

def v2_track_reports(reports):
    # Feed V2 coordinates to existing distinct-time persistence function.
    from kfs_doppler_rotation import track_candidates
    return track_candidates([{**r,"candidate_coordinates_provisional":r["v2_coordinates"]} for r in reports if "v2_coordinates" in r])

def self_test():
    import json
    def scene(l,r,zl,zr):
        v=np.full((360,256),np.nan);z=np.full_like(v,np.nan)
        v[98:100,54:59]=l;v[100,54:59]=(l+r)/2;v[101:103,54:59]=r
        z[98:100,54:59]=zl;z[100,54:59]=25;z[101:103,54:59]=zr
        return v,z
    checks=[]
    # Constructed coherent lobes, NOT a historical replay.
    for name,l,r,zl,zr,expected in [
      ("pomas_1700_like",-24.5,27.5,11,29,True),
      ("pomas_1705_like",-26.5,18.5,11,15,True),
      ("pomas_1710_like",-19,13.5,27,27,True),
      ("weak_echo_1655_like",-30,32,8,8,False),
      ("ordinary_rotation",-12,12,35,35,True),
      ("same_sign",10,32,35,35,False),
      ("near_saturation",-59,59,35,35,False)]:
        v,z=scene(l,r,zl,zr)
        a=bool(v1(v,z,.6,717));b=bool(candidates_v2(v,z,.6,717))
        assert b==expected,name
        checks.append({"fixture":name,"v1":a,"v2":b,"expected_v2":expected})
    v,z=scene(-24.5,27.5,11,29)
    assert not candidates_v2(v,z,7,717)
    v[98,54:59]=0
    assert not candidates_v2(v,z,.6,717),"isolated velocity discontinuity"
    v,z=scene(-24.5,27.5,11,29);v[:,55:]=np.nan
    assert not candidates_v2(v,z,.6,717),"isolated range gate"
    v,z=scene(-24.5,27.5,11,29);z[98,54:59]=8
    assert candidates_v2(v,z,.6,717),"weak but supported echo"
    p={"lon":2.2,"lat":43.0,"azimuthal_shear_s1":.016}
    a={"station":"57","catalog_time":"2026-08-24T15:00:00Z","scan_time_utc":"2026-08-24T14:59:45+00:00","elevation_deg":.6,"v2_coordinates":[p.copy()]}
    b={**a,"elevation_deg":1.0,"scan_time_utc":"2026-08-24T14:58:30+00:00","v2_coordinates":[p.copy()]}
    vertical_support([a,b]);assert a["v2_coordinates"][0]["vertical_support"]
    b["v2_coordinates"][0]["azimuthal_shear_s1"]=-.016
    vertical_support([a,b]);assert not a["v2_coordinates"][0]["vertical_support"]
    print("V2 synthetic comparison",json.dumps(checks))
    print("13 V2 synthetic assertions passed; no archived Pomas input")
if __name__=="__main__":self_test()
