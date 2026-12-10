#!/usr/bin/env python3
"""Experimental CTTH ingestion. Not enabled in production; no credential output."""
import base64, datetime as dt, json, os, re, shutil, tempfile, zipfile
from pathlib import Path
import numpy as np
from collect_mtg_cloud_mask import product_end, iso, UTC, LON0, LAT0, STEP, NX, NY
COLLECTION = "EO:EUM:DAT:0681"
OUT = Path("satellite-ctth/latest.json")

def decode(path):
    from satpy import Scene
    scene = Scene(reader="fci_l2_nc", filenames=[str(path)])
    names = scene.available_dataset_names()
    name = next((n for n in ("cloud_top_temperature", "ctth_tempe", "ctt", "cloud_top_temp") if n in names), None)
    if not name:
        raise ValueError("CTTH temperature dataset not recognised")
    scene.load([name])
    data = scene[name]
    unit = str(data.attrs.get("units", "")).strip().lower()
    values = np.asarray(data.values, dtype=np.float32)
    if unit in {"c", "degc", "celsius", "degree_celsius", "degrees_celsius"}:
        values = values + 273.15
    elif unit not in {"k", "kelvin"}:
        raise ValueError("Unknown temperature units")
    area = data.attrs.get("area")
    if area is None or values.ndim != 2 or tuple(values.shape) != tuple(area.shape):
        raise ValueError("Missing geolocation")
    lon, lat = np.meshgrid(LON0 + STEP*np.arange(NX), LAT0 + STEP*np.arange(NY))
    x, y = area.get_array_indices_from_lonlat(lon, lat)
    geo = ~(np.ma.getmaskarray(x) | np.ma.getmaskarray(y))
    xx, yy = np.ma.filled(x,0).astype(int), np.ma.filled(y,0).astype(int)
    geo &= (xx>=0)&(xx<values.shape[1])&(yy>=0)&(yy<values.shape[0])
    if geo.mean() < .95:
        raise ValueError("Insufficient geographic coverage")
    sampled = np.full(lon.shape,np.nan,dtype=np.float32)
    sampled[geo] = values[yy[geo],xx[geo]]
    valid = np.isfinite(sampled)&(sampled>=170)&(sampled<=330)
    grid = np.full(lon.shape,65535,dtype="<u2")
    grid[valid] = np.rint(sampled[valid]*10).astype("<u2")
    # Missing can mean clear sky, failed retrieval or no observation. No inference.
    # Product quality flags must still be mapped/verified on actual files.
    return grid, float(geo.mean()), float(valid.mean())

def collect(now=None):
    import eumdac
    now = now or dt.datetime.now(UTC)
    key, secret = [os.environ.get(k,"").strip() for k in ("EUMETSAT_CONSUMER_KEY","EUMETSAT_CONSUMER_SECRET")]
    if not key or not secret:
        raise RuntimeError("EUMETSAT credentials unavailable")
    store = eumdac.DataStore(eumdac.AccessToken((key,secret)))
    products = store.get_collection(COLLECTION).search(dtstart=(now-dt.timedelta(minutes=75)).replace(tzinfo=None),dtend=now.replace(tzinfo=None))
    candidates=[]
    for p in products:
        try:
            end=product_end(p)
            if dt.timedelta(0)<=now-end<=dt.timedelta(minutes=35):
                candidates.append((end,str(p),p))
        except ValueError:
            pass
    if not candidates:
        raise RuntimeError("No fresh CTTH product")
    end,_,p=max(candidates,key=lambda x:(x[0],x[1]))
    if OUT.exists() and json.loads(OUT.read_text()).get("observation_utc","")>=iso(end):
        print("No new CTTH scan")
        return
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)
        archive=root/"product.zip"
        with p.open() as stream,archive.open("wb") as target:
            shutil.copyfileobj(stream,target)
        with zipfile.ZipFile(archive) as z:
            files=[f for f in z.infolist() if f.filename.lower().endswith(".nc") and "CTTH" in f.filename.upper()]
            if len(files)!=1 or files[0].file_size>800_000_000:
                raise ValueError("Unexpected CTTH archive")
            path=root/Path(files[0].filename).name
            with z.open(files[0]) as src,path.open("wb") as dst:
                shutil.copyfileobj(src,dst)
        grid,coverage,retrieval=decode(path)
    doc={"schema":1,"source":"EUMETSAT MTG FCI CTTH","collection":COLLECTION,"observation_utc":iso(end),"generated_utc":iso(now),"lon0":LON0,"lat0":LAT0,"step":STEP,"nx":NX,"ny":NY,"unit":"K","scale":0.1,"missing":65535,"byte_order":"little","geographic_coverage":coverage,"retrieval_fraction":retrieval,"quality_validated":False,"grid_b64":base64.b64encode(grid.tobytes()).decode("ascii")}
    OUT.parent.mkdir(exist_ok=True,parents=True)
    if OUT.exists():
        prev=OUT.with_name("previous.json")
        tmp=prev.with_suffix(".tmp")
        tmp.write_bytes(OUT.read_bytes())
        tmp.replace(prev)
    tmp=OUT.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc,separators=(",",":")))
    tmp.replace(OUT)
    print("CTTH experimental snapshot",iso(end))
if __name__=="__main__":
    try:
        collect()
    except Exception as exc:
        # Never echo raw URLs, headers or credentials.
        print("CTTH collection failed:",type(exc).__name__)
        raise SystemExit(1)
