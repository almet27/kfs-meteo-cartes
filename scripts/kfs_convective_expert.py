#!/usr/bin/env python3
"""KFS Orages Expert: experimental point diagnostics (not probabilities).

Input: normalized IFS profile. Heights in m AGL, temperatures K, winds m/s,
pressure hPa, MUCAPE J/kg, interval convective precipitation mm.
Keep missing diagnostics null; no extrapolation or below-ground levels.
Source: https://www.ecmwf.int/en/forecasts/datasets/open-data
"""
import math
from bisect import bisect_left

def number(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)

def interp(rows, height, key):
    if len(rows) < 2 or not rows[0]["z"] <= height <= rows[-1]["z"]:
        return None
    i = bisect_left([r["z"] for r in rows], height)
    if rows[i]["z"] == height:
        return rows[i].get(key) if number(rows[i].get(key)) else None
    a,b = rows[i-1],rows[i]
    if not number(a.get(key)) or not number(b.get(key)):
        return None
    return a[key]+(b[key]-a[key])*(height-a["z"])/(b["z"]-a["z"])

def wind(rows,z):
    u,v = interp(rows,z,"u"),interp(rows,z,"v")
    return (u,v) if number(u) and number(v) else None

def shear(rows,top):
    a,b = wind(rows,10),wind(rows,top)
    return math.hypot(b[0]-a[0],b[1]-a[1]) if a and b else None

def wind_layer(rows, bottom, top):
    # Piecewise-linear hodograph, without extrapolation.
    heights=[bottom]+[r["z"] for r in rows if bottom<r["z"]<top]+[top]
    winds=[wind(rows,z) for z in heights]
    if any(v is None for v in winds):return None
    return list(zip(heights,winds))

def mean_wind(rows,bottom,top):
    layer=wind_layer(rows,bottom,top)
    if not layer:return None
    return tuple(sum((b[0]-a[0])*(a[1][k]+b[1][k])/2
                     for a,b in zip(layer,layer[1:]))/(top-bottom) for k in (0,1))

def right_mover(rows):
    # Bunkers-style estimate using height-weighted means and 10 m as
    # surface proxy. Coarse IFS pressure levels, not a resolved storm motion.
    low=mean_wind(rows,10,500)
    high=mean_wind(rows,5500,6000)
    mean=mean_wind(rows,10,6000)
    if not low or not high or not mean:return None
    du,dv=high[0]-low[0],high[1]-low[1]
    mag=math.hypot(du,dv)
    if mag<1:return None
    return mean[0]+7.5*dv/mag,mean[1]-7.5*du/mag

def helicity(rows,top,motion):
    if not motion:return None
    layer=wind_layer(rows,10,top)
    if not layer:return None
    cu,cv=motion
    return sum((b[1][0]-cu)*(a[1][1]-cv)-(a[1][0]-cu)*(b[1][1]-cv)
               for a,b in zip(layer,layer[1:]))

def temp_crossing(rows,target):
    # First descending crossing from above target; no extrapolation.
    if not rows or rows[0]["z"]>10 or not number(rows[0].get("t")):return None
    if rows[0]["t"]<target:return None
    for a,b in zip(rows,rows[1:]):
        if not number(a.get("t")) or not number(b.get("t")):return None
        if a["t"]>=target>=b["t"] and a["t"]!=b["t"]:
            return a["z"]+(b["z"]-a["z"])*(a["t"]-target)/(a["t"]-b["t"])
    return None

def freezing_level(rows):
    if not rows or rows[0]["z"] > 10:
        return None
    # Lowest upward warm-to-cold crossing; elevated warm layers not diagnosed.
    if not number(rows[0].get("t")):
        return None
    if rows[0]["t"] <= 273.15:
        return 0.0
    for a,b in zip(rows,rows[1:]):
        if not number(a.get("t")) or not number(b.get("t")):
            return None
        if a["t"] >= 273.15 >= b["t"] and a["t"] != b["t"]:
            return a["z"]+(b["z"]-a["z"])*(a["t"]-273.15)/(a["t"]-b["t"])
    return None

def diagnose(surface,profile):
    """Return environmental ingredients; low-level shear is coarse IFS only."""
    sp=surface.get("p")
    rows=[dict(r) for r in profile if number(sp) and number(r.get("p"))
          and 0<r["p"]<sp and number(r.get("z")) and r["z"]>10]
    if all(number(surface.get(k)) for k in ("u10","v10")):
        rows.append(dict(z=10,u=surface["u10"],v=surface["v10"],t=surface.get("t2")))
    if all(number(surface.get(k)) for k in ("u100","v100")):
        rows=[r for r in rows if r["z"]!=100]
        rows.append(dict(z=100,u=surface["u100"],v=surface["v100"]))
    rows=sorted({r["z"]:r for r in rows}.values(),key=lambda r:r["z"])
    thermal=[r for r in rows if number(r.get("t"))]
    # Do not drop missing thermal levels except the intentional wind-only 100 m.
    thermal=[r for r in rows if "t" in r or r["z"]!=100]
    lapse=None
    a=next((r for r in thermal if r.get("p")==700),None)
    b=next((r for r in thermal if r.get("p")==500),None)
    if a and b and number(a.get("t")) and number(b.get("t")) and b["z"]>a["z"]:
        lapse=1000*(a["t"]-b["t"])/(b["z"]-a["z"])
    t,td=surface.get("t2"),surface.get("td2")
    lcl=125*max(0,t-td) if number(t) and number(td) else None
    cape=surface.get("mucape")
    cp=surface.get("convective_mm")
    s6=shear(rows,6000)
    rm=right_mover(rows)
    h3=helicity(rows,3000,rm)
    t10=temp_crossing(thermal,263.15)
    t30=temp_crossing(thermal,243.15)
    return {"mucape_jkg":cape if number(cape) and cape>=0 else None,
            "convective_interval_mm":cp if number(cp) and cp>=0 else None,
            "shear_10m_1km_ms":shear(rows,1000),
            "shear_10m_3km_ms":shear(rows,3000),
            "shear_10m_6km_ms":s6,
            "lapse_700_500_k_km":lapse,
            "freezing_level_agl_m":freezing_level(thermal),
            "surface_lcl_approx_agl_m":lcl,
            "mucape_shear_product":math.sqrt(2*cape)*s6 if number(cape) and cape>=0 and number(s6) else None,
            "srh_10m_3km_approx_m2s2":h3,
            "hail_growth_layer_depth_m":t30-t10 if number(t10) and number(t30) and t30>=t10 else None,
            "temperature_500_c":b["t"]-273.15 if b and number(b.get("t")) else None,
            "srh":None,"stp":None,"ship":None,"scp":None,"dcape":None,
            "low_level_resolution":"coarse pressure levels; not a tornado forecast",
            "probability":None,"experimental":True}

def selftest():
    s=dict(p=1000,u10=0,v10=0,u100=1,v100=0,t2=293.15,td2=285.15,mucape=800,convective_mm=0)
    p=[dict(p=925,z=1000,u=5,v=0,t=283.15),
       dict(p=700,z=3000,u=15,v=0,t=273.15),
       dict(p=500,z=6000,u=30,v=0,t=255.15)]
    d=diagnose(s,p)
    assert d["shear_10m_6km_ms"]==30
    assert abs(d["lapse_700_500_k_km"]-6)<1e-9
    assert d["freezing_level_agl_m"]==3000
    assert d["surface_lcl_approx_agl_m"]==1000
    assert d["stp"] is None and d["probability"] is None
    assert diagnose(s,p[:-1])["shear_10m_6km_ms"] is None
    assert diagnose({},p)["shear_10m_1km_ms"] is None
    # Linear eastward shear gives positive right-moving SRH.
    winds=[dict(z=z,u=z/200,v=0) for z in (10,100,500,1000,3000,5500,6000)]
    motion=right_mover(winds)
    assert motion and abs(motion[1]+7.5)<1e-8
    assert abs(helicity(winds,3000,motion)-7.5*(3000-10)/200)<1e-8
    assert right_mover(winds[:-1]) is None
    assert helicity(winds,7000,motion) is None
    assert math.isclose(temp_crossing([dict(z=10,t=273.15),dict(z=2010,t=253.15)],263.15),1010,abs_tol=1e-8)
    print("KFS experimental diagnostics: synthetic checks passed")

if __name__=="__main__":
    selftest()
