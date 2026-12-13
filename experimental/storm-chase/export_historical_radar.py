#!/usr/bin/env python3
"""Replay a past UTC day using real KFS archived numeric radar samples.
No forecast reconstruction, no interpolation across missing frames.
"""
import argparse,json,subprocess,re,math
from pathlib import Path
from datetime import datetime,timezone,timedelta
from concurrent.futures import ThreadPoolExecutor
import numpy as np
from PIL import Image
DAY_RE=re.compile(r"radar-(\d{12})\.npz$")
PALETTE=np.array([(0,0,0,0),(72,61,138,190),(33,28,201,210),(0,163,224,230),(0,130,185,235),(255,221,0,245),(255,129,0,250),(193,0,0,255)],dtype=np.uint8)
LEVELS=[.1,.3,1,3,8,15,30]
def render(path,stamp):
    with np.load(path,allow_pickle=False) as d:
        assert int(d["schema"])==1 and str(d["source"])=="Météo-France ACRR 500m"
        assert str(d["unit"])=="mm" and int(d["interval_minutes"])==5
        t=datetime.fromisoformat(str(d["valid_utc"]))
        assert t==stamp
        lon,lat,v,q=(d[k] for k in ("lon","lat","values","quality"))
        assert lon.shape==lat.shape==v.shape==q.shape==(276,401)
        assert np.allclose(lon,np.broadcast_to(np.linspace(-6,10,401),lon.shape),atol=.00002)
        assert np.allclose(lat,np.broadcast_to(np.linspace(52,41,276)[:,None],lat.shape),atol=.00002)
        assert np.all((q<=100)|(q>=254))
        valid=np.isfinite(v)&(q<=100)&(v>=0)
        # Native archived sample is 0.04°, not the full 500 m source.
        ix=np.rint((-5.8+(np.arange(730)+.5)/46+6)/.04).astype(int)
        iy=np.rint((52-(51.6-(np.arange(735)+.5)/65))/.04).astype(int)
        inside=(iy[:,None]>=0)&(iy[:,None]<276)&(ix[None,:]>=0)&(ix[None,:]<401)
        xx=np.clip(ix,0,400);yy=np.clip(iy,0,275)
        w=v[yy[:,None],xx[None,:]]
        good=inside&valid[yy[:,None],xx[None,:]]
        idx=np.searchsorted(LEVELS,np.where(good,w,0)*12,side="right")
        rgba=PALETTE[idx];rgba[~good]=(125,145,160,100)
        return Image.fromarray(rgba),float(good.mean())
def main(day):
    day=datetime.strptime(day,"%Y-%m-%d").replace(tzinfo=timezone.utc)
    assert day+timedelta(days=1)<=datetime.now(timezone.utc),"past UTC day only"
    assets=json.loads(subprocess.check_output(["gh","api","--paginate","--slurp","repos/almet27/kfs-meteo-cartes/releases/tags/mf-radar-hd"]))[0]
    rid=assets["id"]
    pages=json.loads(subprocess.check_output(["gh","api","--paginate","--slurp",f"repos/almet27/kfs-meteo-cartes/releases/{rid}/assets?per_page=100"]))
    rows=[]
    for a in (a for page in pages for a in page):
        m=DAY_RE.fullmatch(a["name"])
        if not m:continue
        stamp=datetime.strptime(m[1],"%Y%m%d%H%M").replace(tzinfo=timezone.utc)
        if day<=stamp<day+timedelta(days=1) and stamp.minute%5==0 and 0<a["size"]<=5000000:
            rows.append((a,stamp))
    print("Archive assets for day:",len(rows),flush=True)
    out=Path("replay-output");out.mkdir(exist_ok=True)
    def one(row):
        a,t=row
        p=out/a["name"]
        try:
            subprocess.run(["gh","api","-H","Accept: application/octet-stream",f"repos/almet27/kfs-meteo-cartes/releases/assets/{a['id']}"],stdout=p.open("wb"),check=True,timeout=40)
            im,c=render(p,t)
            name="replay-"+t.strftime("%Y%m%d%H%M")+".png"
            im.save(out/name,optimize=True)
            return {"at":t.isoformat(),"file":name,"coverage":round(c,4)}
        except Exception as e:
            print("Skipped",a["name"],type(e).__name__,flush=True)
            return None
        finally:p.unlink(missing_ok=True)
    with ThreadPoolExecutor(max_workers=4) as pool:
        frames=sorted(filter(None,pool.map(one,rows)),key=lambda a:a["at"])
    assert frames,"No real frames available for chosen day"
    d={"schema":1,"mode":"historical_observed","source":"Météo-France ACRR 500m / KFS numeric archive","sample_resolution_degrees":.04,"projection":"KFS-stations-730x735-v2","palette":"piaf-wcs-v1","day":day.date().isoformat(),"timezone":"UTC","interval_minutes":5,"expected_frames":288,"frames":frames}
    (out/"manifest.json").write_text(json.dumps(d,separators=(",",":")))
    print("Published candidate frames",len(frames),"of 288",flush=True)
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--day",required=True);main(p.parse_args().day)
