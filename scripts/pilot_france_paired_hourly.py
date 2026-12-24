#!/usr/bin/env python3
"""Read-only pilot for paired hourly precipitation and phase over KFS France+neighbours.
Amounts are exactly hourly accumulations. Phases describe model diagnostic at valid time,
not all precipitation during the preceding hour. No production maps modified."""
from datetime import datetime,timedelta,timezone
from pathlib import Path
from urllib.request import Request,urlopen
from concurrent.futures import ThreadPoolExecutor
from tempfile import TemporaryFile
import bz2,json,re,numpy as np
from scipy.interpolate import RegularGridInterpolator
from eccodes import codes_grib_new_from_file,codes_get,codes_get_array,codes_release
from build_france_neighbours_gfs import LON,LAT,iso,get
from scipy.spatial import cKDTree
ICON_BASE="https://opendata.dwd.de/weather/nwp/v1/m/icon-eu/p/"
def icon_url(run,field,h):
    return ICON_BASE+field.upper()+"/r/"+run.strftime("%Y-%m-%dT%H:00")+"/s/"+f"PT{h:03d}H00M.grib2"
def step_hours(value):
    if isinstance(value,(int,float)):return float(value)
    match=re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)([smhd]?)",str(value).strip())
    if not match:raise ValueError("Unknown GRIB step "+str(value))
    return float(match[1])*{"":1,"h":1,"m":1/60,"s":1/3600,"d":24}[match[2]]
OUT=Path("forecast-maps/france/neighbours-hourly-pilot")
UTC=timezone.utc
UA={"User-Agent":"KFS Meteo paired native hourly pilot"}
def fetch(url,headers={}):
    with urlopen(Request(url,headers={**UA,**headers}),timeout=60) as r:
        if "Range" in headers and r.status!=206:raise ValueError("range not honoured")
        b=r.read(16_000_001)
        if len(b)>16_000_000:raise ValueError("too large")
        return b
def decode(raw,run,h,method):
    with TemporaryFile() as f:
        f.write(raw);f.seek(0)
        g=codes_grib_new_from_file(f)
        if g is None:raise ValueError("GRIB expected")
        try:
            if int(get(g,"dataDate"))!=int(run.strftime("%Y%m%d")) or int(get(g,"dataTime"))!=run.hour*100 or step_hours(get(g,"endStep"))!=h:
                raise ValueError("wrong run or lead")
            lat=np.asarray(codes_get_array(g,"latitudes"));lon=(np.asarray(codes_get_array(g,"longitudes"))+180)%360-180
            vals=np.asarray(codes_get_array(g,"values"),float)
            mask=(lat>=39.1)&(lat<=54.65)&(lon>=-9.4)&(lon<=13.9)
            x,y,z=lon[mask],lat[mask],vals[mask]
            xs,ys=np.unique(x),np.unique(y)
            if len(z)!=len(xs)*len(ys) or not np.isfinite(z).all() or np.max(np.abs(z))>1e6:raise ValueError("invalid native rectangle")
            z=z[np.lexsort((x,y))].reshape(len(ys),len(xs))
            out=RegularGridInterpolator((ys,xs),z,method=method,bounds_error=True)(np.stack(np.meshgrid(LAT,LON,indexing="ij"),axis=-1))
            meta={k:get(g,k) for k in ("shortName","units","stepType","typeOfLevel","level","startStep","endStep","gridType","parameterNumber","parameterCategory")}
            return out,meta
        finally:codes_release(g)
def gfs(run,h):
    base=f"https://noaa-gfs-bdp-pds.s3.amazonaws.com/gfs.{run:%Y%m%d}/{run:%H}/atmos/gfs.t{run.hour:02}z.pgrb2.0p25.f{h:03d}"
    rows=[p.split(":") for p in fetch(base+".idx").decode("ascii").splitlines()]
    targets=[]
    for i,p in enumerate(rows[:-1]):
        if len(p)<6 or p[4]!="surface":continue
        if p[3] not in ("APCP","CRAIN","CSNOW","CFRZR","CICEP","CAPE","GUST","ASNOW"):continue
        if p[3]=="APCP" and not re.search(rf"(?:^| )([0-9]+)-{h} hour acc",p[5]):continue
        targets.append((p[3],p[5],int(p[1]),int(rows[i+1][1])-1))
    results={}
    for name,interval,a,b in targets:
        try:
            v,m=decode(fetch(base,{"Range":f"bytes={a}-{b}"}),run,h,"nearest")
            key=name+"_"+str(step_hours(m["startStep"])) if name=="APCP" else name
            if key not in results or m["stepType"]=="instant" or name=="APCP":
                results[key]=(v,m)
        except Exception as e:print("GFS optional",h,name,str(e)[:160],flush=True)
    return results
def icon_raw(run,field,h):
    raw=fetch(icon_url(run,field,h))
    if raw[:4]==b"BZh":raw=bz2.decompress(raw)
    with TemporaryFile() as f:
        f.write(raw);f.seek(0)
        g=codes_grib_new_from_file(f)
        if g is None:raise ValueError("ICON GRIB expected")
        try:
            if int(get(g,"dataDate"))!=int(run.strftime("%Y%m%d")) or int(get(g,"dataTime"))!=run.hour*100 or step_hours(get(g,"endStep"))!=h:
                raise ValueError("wrong ICON cycle or lead")
            meta={k:get(g,k) for k in ("shortName","units","stepType","typeOfLevel","level","startStep","endStep","gridType","parameterNumber","parameterCategory","uuidOfHGrid","numberOfDataPoints","numberOfGridUsed")}
            vals=np.asarray(codes_get_array(g,"values"),float)
            if not np.isfinite(vals).all() or len(vals)<100000:raise ValueError("invalid native field")
            return vals,meta
        finally:codes_release(g)
def icon_coord(run):
    y,ym=icon_raw(run,"CLAT",0);x,xm=icon_raw(run,"CLON",0)
    if len(x)!=len(y) or ym["uuidOfHGrid"]!=xm["uuidOfHGrid"] or ym["numberOfGridUsed"]!=xm["numberOfGridUsed"]:raise ValueError("ICON geometry mismatch")
    print("ICON coordinate metadata",len(x),ym,xm,flush=True)
    for arr,m in ((x,xm),(y,ym)):
        unit=str(m["units"]).lower()
        if unit in ("rad","radian","radians"):arr[:]=np.rad2deg(arr)
        elif unit not in ("deg","degree","degrees","degrees_north","degrees_east","degree n","degree e"):raise ValueError("Unknown ICON coord unit "+unit)
    if np.max(np.abs(y))>90.01 or np.max(np.abs(x))>360.1:raise ValueError("Invalid coordinates")
    def xyz(lat,lon):
        lat,lon=np.deg2rad(lat),np.deg2rad(lon)
        return np.stack((np.cos(lat)*np.cos(lon),np.cos(lat)*np.sin(lon),np.sin(lat)),axis=-1)
    target=xyz(*np.meshgrid(LAT,LON,indexing="ij"))
    distance,indices=cKDTree(xyz(y,x)).query(target)
    if float(distance.max())>0.0019:raise ValueError("ICON native grid insufficient coverage")
    print("ICON remapping native nearest max km",float(distance.max())*6371,flush=True)
    return indices,len(x),ym["uuidOfHGrid"],ym["numberOfGridUsed"]
def icon(run,h,geometry):
    results={}
    idx,n,uuid,gridnum=geometry
    for field in ("tot_prec","ww","vmax_10m","cape_ml","snow_gsp","snow_con"):
        try:
            vals,m=icon_raw(run,field,h)
            if len(vals)!=n or m["uuidOfHGrid"]!=uuid or m["numberOfGridUsed"]!=gridnum:raise ValueError("ICON geometry mismatch")
            results[field]=(vals[idx],m)
        except Exception as e:print("ICON optional",h,field,str(e)[:150],flush=True)
    return results
def hourly(rows,h,kind,lead_offset=0,duration=1):
    end=h+lead_offset
    items=rows[h]
    candidates=[]
    for k,(v,m) in items.items():
        if not (k.startswith("APCP_") if kind=="gfs" else k=="tot_prec"):continue
        if m["stepType"]!="accum" or m["units"] not in ("kg m**-2","kg m-2","mm"):continue
        s=step_hours(m["startStep"])
        if s==end-duration:
            if np.isfinite(v).all() and float(v.min())>=-.15:return np.maximum(v,0)
            continue
        if s>=end-duration:continue
        for pk,(pv,pm) in rows.get(h-duration,{}).items():
            if not(pk.startswith("APCP_") if kind=="gfs" else pk=="tot_prec"):continue
            if pm["stepType"]!="accum" or pm["units"]!=m["units"] or step_hours(pm["startStep"])!=s or step_hours(pm["endStep"])!=end-duration:continue
            d=v-pv
            if np.min(d)>=-.15:candidates.append((s,np.maximum(d,0)))
    return max(candidates,key=lambda x:x[0])[1] if candidates else None
def icon_hourly_snow(rows,h,offset):
    end=h+offset
    result=[]
    for field in ("snow_gsp","snow_con"):
        current=rows[h].get(field)
        if current is None:return None
        a,m=current
        if m["stepType"]!="accum" or m["units"] not in ("kg m**-2","kg m-2","mm") or m["typeOfLevel"]!="surface":return None
        start=step_hours(m["startStep"])
        if start==end-1:d=a
        else:
            prev=rows.get(h-1,{}).get(field)
            if prev is None:return None
            b,p=prev
            if start>=end-1 or p["stepType"]!="accum" or p["units"]!=m["units"] or step_hours(p["startStep"])!=start or step_hours(p["endStep"])!=end-1:return None
            d=a-b
        if not np.isfinite(d).all() or float(d.min())<-.15:return None
        result.append(np.maximum(d,0))
    return result[0]+result[1]
def icon_gust_hour(items,end):
    pair=items.get("vmax_10m")
    if pair is None:return None
    a,m=pair
    if m["stepType"]!="max" or m["units"] not in ("m s**-1","m s-1","m/s") or m["typeOfLevel"]!="heightAboveGround" or m["level"]!=10 or step_hours(m["startStep"])!=end-1 or step_hours(m["endStep"])!=end:return None
    if not np.isfinite(a).all() or float(a.min())<0 or float(a.max())>150:return None
    return a*3.6
def clean(a):return [round(float(v),3) if np.isfinite(v) else None for v in a.reshape(-1)]
def phase_gfs(a):
    keys=("CRAIN","CSNOW","CFRZR","CICEP")
    if not all(k in a and a[k][1]["stepType"]=="instant" and np.isin(a[k][0],(0,1)).all() for k in keys):return None
    flags=np.stack([a[k][0]>.5 for k in keys]);n=flags.sum(0)
    return np.where(n==1,np.array([61,71,66,79])[flags.argmax(0)],np.where(n>1,100,-1))
def find_icon_cycle(valid_start,valid_end):
    listing=fetch(ICON_BASE+"TOT_PREC/r/").decode("utf-8")
    stamps=sorted(set(re.findall(r"202[0-9]-\d\d-\d\dT\d\d:00",listing)),reverse=True)
    print("ICON run inventory",stamps,flush=True)
    now=datetime.now(UTC)
    for stamp in stamps:
        candidate=datetime.fromisoformat(stamp).replace(tzinfo=UTC)
        if candidate>now or now-candidate>timedelta(hours=24):continue
        first=int((valid_start-candidate).total_seconds()/3600)
        last=int((valid_end-candidate).total_seconds()/3600)
        if first<1 or last>(78 if candidate.hour%6==0 else 30):continue
        try:
            url=icon_url(candidate,"TOT_PREC",first).rsplit("/",1)[0]+"/"
            files=fetch(url).decode("utf-8")
            required=[icon_url(candidate,"TOT_PREC",h).rsplit("/",1)[1] for h in (first,last)]
            if all(f in files for f in required):
                geometry=icon_coord(candidate)
                print("ICON cycle selected",iso(candidate),first,last,flush=True)
                return candidate,geometry
        except Exception as e:print("ICON candidate",iso(candidate),str(e)[:200],flush=True)
    return None,None
def extend_three_hour(run,icon_run,icon_geometry,last_hour):
    offset=int((run-icon_run).total_seconds()/3600)
    # Native main ICON-EU cycles have 3-hour fields through lead 120.
    if icon_run.hour%6!=0:raise ValueError("3-hour pilot requires a main ICON cycle")
    first=((last_hour//3)+1)*3
    last=((120-offset)//3)*3
    ends=list(range(first,last+1,3))
    if not ends:raise ValueError("No extended three-hour validity")
    steps=sorted(set(ends+[h-3 for h in ends]))
    with ThreadPoolExecutor(max_workers=4) as pool:
        g=dict(zip(steps,pool.map(lambda h:gfs(run,h),steps)))
        i=dict(zip(steps,pool.map(lambda h:icon(icon_run,h+offset,icon_geometry),steps)))
    extended=[]
    pending=[]
    for h in ends:
        a,b=hourly(g,h,"gfs",duration=3),hourly(i,h,"icon",offset,duration=3)
        gp=phase_gfs(g[h]); ww=i[h].get("ww")
        if a is None or b is None or gp is None or ww is None or not np.isin(ww[0],np.arange(100)).all() or not np.isfinite(a).all() or not np.isfinite(b).all():
            print("PAIRED3 missing",h,flush=True)
            continue
        name=f"paired3-{run:%Y%m%d%H}-h{h:03}.json"
        data={"schema":1,"status":"pilot_not_operational","model_runs":{"gfs":iso(run),"icon_eu":iso(icon_run)},"valid_utc":iso(run+timedelta(hours=h)),"interval_start_utc":iso(run+timedelta(hours=h-3)),"interval_hours":3,"lon":LON.tolist(),"lat":LAT.tolist(),"spacing":.25,"fields":{"gfs_3h_mm":clean(a),"icon_3h_mm":clean(b),"gfs_phase_at_valid":clean(gp),"icon_ww_at_valid":clean(ww[0])},"metadata":{source:{k:m for k,(v,m) in rows.items()} for source,rows in (("gfs_end",g[h]),("gfs_start",g[h-3]),("icon_end",i[h]),("icon_start",i[h-3]))}}
        stats={"gfs_3h_max_mm":float(a.max()),"icon_3h_max_mm":float(b.max()),"gfs_phase_codes":sorted(set(gp.astype(int).ravel().tolist())),"icon_ww_codes":sorted(set(ww[0].astype(int).ravel().tolist()))}
        pending.append((name,data))
        extended.append({"file":name,"valid_utc":data["valid_utc"],"interval_start_utc":data["interval_start_utc"],"statistics":stats})
        print("PAIRED3",h,json.dumps(stats),flush=True)
    if len(extended)!=len(ends):raise ValueError(f"Expected {len(ends)} three-hour frames, got {len(extended)}; existing extended manifest preserved")
    for name,data in pending:
        (OUT/name).write_text(json.dumps(data,separators=(",",":"),allow_nan=False))
    (OUT/"latest3h.json").write_text(json.dumps({"schema":1,"status":"pilot_not_operational","interval_hours":3,"run_utc":iso(run),"icon_run_utc":iso(icon_run),"frames":extended},separators=(",",":"),allow_nan=False))
def main():
    run=datetime.fromisoformat(json.loads(Path("forecast-maps/france/neighbours-gfs/latest.json").read_text())["run_utc"].replace("Z","+00:00"))
    start=max(2,int((datetime.now(UTC)-run).total_seconds()//3600))
    hours=list(range(start-1,start+48))
    with ThreadPoolExecutor(max_workers=4) as pool:
        g=dict(zip(hours,pool.map(lambda h:gfs(run,h),hours)))
        icon_run,icon_geometry=find_icon_cycle(run+timedelta(hours=hours[0]),run+timedelta(hours=hours[-1]))
        if icon_run is None:
            for h in hours[:2]:
                print("GFS phase diagnostic",h,json.dumps({k:m for k,(v,m) in g[h].items()}),flush=True)
            raise RuntimeError("No current ICON-EU source files for paired valid hours, GFS alone not KFS")
        icon_lead_offset=int((run-icon_run).total_seconds()/3600)
        i=dict(zip(hours,pool.map(lambda h:icon(icon_run,h+icon_lead_offset,icon_geometry),hours)))
    OUT.mkdir(parents=True,exist_ok=True)
    frames=[]
    for h in hours[1:]:
        a,b=hourly(g,h,"gfs"),hourly(i,h,"icon",icon_lead_offset)
        gp=phase_gfs(g[h]); ww=i[h].get("ww")
        meta={source:{k:m for k,(v,m) in rows.items()} for source,rows in (("gfs",g[h]),("icon",i[h]))}
        stats={"gfs_hour_mm":None if a is None else float(a.max()),"icon_hour_mm":None if b is None else float(b.max()),"gfs_phase_codes":None if gp is None else sorted(set(gp.astype(int).ravel().tolist())),"icon_ww_codes":None if ww is None else sorted(set(ww[0].astype(int).ravel().tolist()))}
        print("PAIRED",h,json.dumps(stats),flush=True)
        if a is None or b is None or gp is None or ww is None or not np.isin(ww[0],np.arange(100)).all() or not np.isfinite(a).all() or not np.isfinite(b).all():continue
        name=f"paired-{run:%Y%m%d%H}-h{h:03}.json"
        data={"schema":1,"status":"pilot_not_operational","model_runs":{"gfs":iso(run),"icon_eu":iso(icon_run)},"valid_utc":iso(run+timedelta(hours=h)),"interval_start_utc":iso(run+timedelta(hours=h-1)),"lon":LON.tolist(),"lat":LAT.tolist(),"spacing":.25,"fields":{"gfs_hour_mm":clean(a),"icon_hour_mm":clean(b),"gfs_phase_at_valid":None if gp is None else clean(gp),"icon_ww_at_valid":None if ww is None else clean(ww[0])},"metadata":meta,"statistics":stats}
        gust=icon_gust_hour(i[h],h+icon_lead_offset)
        snow=icon_hourly_snow(i,h,icon_lead_offset)
        if gust is not None:
            data["fields"]["icon_gust1h_kmh"]=clean(gust)
            stats["icon_gust1h_max_kmh"]=float(gust.max())
        if snow is not None:
            data["fields"]["icon_snow_water1h_mm"]=clean(snow)
            stats["icon_snow_water1h_max_mm"]=float(snow.max())
        (OUT/name).write_text(json.dumps(data,separators=(",",":"),allow_nan=False))
        frames.append({"file":name,"valid_utc":data["valid_utc"],"statistics":stats})
    if len(frames)!=48:raise RuntimeError(f"Expected 48 paired hours, received {len(frames)}; existing manifest preserved")
    (OUT/"latest.json").write_text(json.dumps({"schema":1,"status":"pilot_not_operational","run_utc":iso(run),"icon_run_utc":iso(icon_run),"frames":frames},separators=(",",":"),allow_nan=False))
    try:extend_three_hour(run,icon_run,icon_geometry,hours[-1])
    except Exception as e:print("Extended 3h pilot unavailable; hourly unchanged:",str(e)[:250],flush=True)
if __name__=="__main__":main()
