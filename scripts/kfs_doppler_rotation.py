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
