#!/usr/bin/env python3
"""Archive actual OPERA CIRRUS maximum reflectivity, replay only."""
import io,json,math
from pathlib import Path
from datetime import datetime,timezone,timedelta
from concurrent.futures import ThreadPoolExecutor
import requests,h5py,numpy as np
from pyproj import CRS,Transformer
from PIL import Image
BASE="https://s3.waw3-1.cloudferro.com/openradar-archive"
START=datetime(2026,6,26,16,tzinfo=timezone.utc)
END=START+timedelta(hours=14)
BOUNDS=[-1,47.5,2.5,50]
WIDTH,HEIGHT=644,650
LEVELS=[5,15,25,35,45,55,65]
COLORS=np.array([(0,0,0,0),(110,155,201,180),(33,151,204,205),(28,173,110,220),(246,211,45,235),(246,126,37,240),(215,43,47,250),(177,55,203,255)],dtype=np.uint8)
def txt(x):return x.decode() if isinstance(x,bytes) else str(x)
def timestamp(a,d,t):return datetime.strptime(txt(a[d])+txt(a[t]),"%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)
def retrieve(t):
    u=BASE+t.strftime("/%Y/%m/%d/OPERA/COMP/OPERA@%Y%m%dT%H%M@0@DBZH.h5")
    b=bytearray()
    with requests.get(u,stream=True,timeout=(12,60)) as r:
        r.raise_for_status()
        for chunk in r.iter_content(1024*1024):
            b.extend(chunk)
            if len(b)>100_000_000:raise ValueError("Oversized product")
    with h5py.File(io.BytesIO(b),"r") as f:
        meta=f["what"].attrs;w=f["where"].attrs;d=f["dataset1/what"].attrs;a=f["dataset1/data1/what"].attrs
        assert txt(meta["object"])=="COMP" and txt(a["quantity"])=="DBZH" and txt(d["product"])=="MAX"
        assert timestamp(meta,"date","time")==timestamp(d,"enddate","endtime")==t
        begin=timestamp(d,"startdate","starttime")
        assert timedelta(minutes=5)<=t-begin<=timedelta(minutes=11)
        nx,ny=int(w["xsize"]),int(w["ysize"]);dx,dy=float(w["xscale"]),float(w["yscale"])
        assert (nx,ny,dx,dy)==(3800,4400,1000.,1000.)
        tr=Transformer.from_crs("EPSG:4326",CRS.from_user_input(txt(w["projdef"])),always_xy=True)
        x0,y0=tr.transform(float(w["UL_lon"]),float(w["UL_lat"]))
        for k,(ex,ey) in {"UR":(x0+nx*dx,y0),"LL":(x0,y0-ny*dy),"LR":(x0+nx*dx,y0-ny*dy)}.items():
            xx,yy=tr.transform(float(w[k+"_lon"]),float(w[k+"_lat"]))
            assert math.hypot(xx-ex,yy-ey)<2
        west,south,east,north=BOUNDS
        lon,lat=np.meshgrid(west+(np.arange(WIDTH)+.5)*(east-west)/WIDTH,north-(np.arange(HEIGHT)+.5)*(north-south)/HEIGHT)
        x,y=tr.transform(lon,lat);ix=np.floor((x-x0)/dx).astype(int);iy=np.floor((y0-y)/dy).astype(int)
        assert ix.min()>=0 and ix.max()<nx and iy.min()>=0 and iy.max()<ny
        raw=f["dataset1/data1/data"];assert raw.shape==(ny,nx)
        xa,xb,ya,yb=ix.min(),ix.max()+1,iy.min(),iy.max()+1
        z=raw[ya:yb,xa:xb][iy-ya,ix-xa]
        valid=np.isfinite(z)&(z!=a["nodata"]);detected=valid&(z!=a["undetect"])
        dbz=np.where(detected,z.astype(float)*float(a["gain"])+float(a["offset"]),-99.)
        assert np.all((dbz[detected]>=-40)&(dbz[detected]<=100))
        rgba=COLORS[np.searchsorted(LEVELS,dbz,side="right")];rgba[~valid]=(125,145,160,100)
        return Image.fromarray(rgba),float(valid.mean()),float(dbz[detected].max()) if detected.any() else None,begin
def main():
    out=Path("june26-opera-night");out.mkdir(exist_ok=True)
    times=[START+timedelta(minutes=5*i) for i in range(169)]
    def one(t):
        try:
            im,c,mx,begin=retrieve(t)
            file=t.strftime("opera-%Y%m%d%H%M.png");im.save(out/file,optimize=True)
            print("Validated",t.isoformat(),"coverage",round(c,4),"max dBZ",mx,flush=True)
            return {"at":t.isoformat(),"start_utc":begin.isoformat(),"availability_utc":(t+timedelta(minutes=5)).isoformat(),"file":file,"coverage":round(c,4),"max_dbz":mx}
        except Exception as exc:
            print("Skipped",t.isoformat(),type(exc).__name__,flush=True);return None
    with ThreadPoolExecutor(max_workers=4) as pool:rows=list(filter(None,pool.map(one,times)))
    assert rows,"No validated archive"
    rows.sort(key=lambda r:r["at"])
    m={"schema":1,"case":"normandie-20260626-27","mode":"historical_observed","source":"EUMETNET OPERA CIRRUS","license":"CC BY 4.0","quantity":"DBZH","unit":"dBZ","native_resolution_m":1000,"projection":"EPSG:4326 regional nearest neighbour","bounds_wsen":BOUNDS,"width":WIDTH,"height":HEIGHT,"levels_dbz":LEVELS,"availability_basis":"nominal observation + 5 min, original delivery latency unknown","expected_frames":169,"frames":rows}
    (out/"manifest.json").write_text(json.dumps(m,separators=(",",":"),allow_nan=False))
    print("Validated OPERA frames",len(rows),"of 169",flush=True)
if __name__=="__main__":main()
