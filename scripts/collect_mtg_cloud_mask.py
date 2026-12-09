#!/usr/bin/env python3
"""KFS: compact local cloud detection fraction from official MTG FCI CLM.
Not a direct measurement of hemispheric sky cover or low-cloud height.
Unknown, dust, ash, snow/ice and unprocessed categories remain missing.
"""
import base64
import datetime as dt
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import zipfile
import numpy as np

COLLECTION = "EO:EUM:DAT:0678"
OUT = Path("satellite-cloud/latest.json")
LON0, LAT0, STEP, NX, NY = -6., 41., .05, 331, 221
UTC = dt.timezone.utc

def iso(t):
    return t.astimezone(UTC).isoformat().replace("+00:00", "Z")

def classify(values, flags, meanings):
    if isinstance(meanings, str):
        meanings = meanings.split()
    flags = list(flags)
    if len(flags) != len(meanings):
        raise ValueError("Invalid cloud state flags")
    cloudy, clear = [], []
    for value, name in zip(flags, meanings):
        name = re.sub(r"[^a-z0-9]+", "_", str(name).split("(",1)[0].lower()).strip("_")
        if name in {"cloud_contaminated", "cloud_filled", "cloudy", "cloud", "probably_cloudy", "fully_cloudy", "partly_cloudy"}:
            cloudy.append(value)
        elif name in {"clear", "clear_sky", "cloud_free", "clear_land", "clear_water", "clear_over_land", "clear_over_water", "cloud_free_land", "cloud_free_sea", "clear_over_sea"}:
            clear.append(value)
    if not cloudy or not clear:
        raise ValueError("Unrecognised CLM categorical legend: "+repr(list(zip(flags,meanings)))[:1400])
    result = np.full(np.shape(values), np.nan, dtype=np.float32)
    result[np.isin(values, clear)] = 0.
    result[np.isin(values, cloudy)] = 1.
    return result

def decode(path):
    from satpy import Scene
    scene = Scene(reader="fci_l2_nc", filenames=[str(path)])
    names = scene.available_dataset_names()
    name = next((v for v in ("cloud_state", "cloud_mask", "clm") if v in names), None)
    if not name:
        raise ValueError("No CLM dataset recognised")
    scene.load([name])
    data = scene[name]
    values = np.asarray(data.values, dtype=np.float32)
    flags = data.attrs.get("flag_values")
    meanings = data.attrs.get("flag_meanings")
    if flags is None or meanings is None:
        raise ValueError("CLM category metadata unavailable")
    binary = classify(values, flags, meanings)
    area = data.attrs.get("area")
    if area is None or binary.ndim != 2 or tuple(binary.shape) != tuple(area.shape):
        raise ValueError("Missing or incompatible geolocation")
    lon, lat = np.meshgrid(LON0 + STEP*np.arange(NX), LAT0 + STEP*np.arange(NY))
    samples = []
    # Nine neighbouring samples, using the native satellite projection, not
    # screenshot colours. Count cloud detections only in valid pixels.
    for dx in (-.025, 0., .025):
        for dy in (-.025, 0., .025):
            x, y = area.get_array_indices_from_lonlat(lon+dx, lat+dy)
            valid = ~(np.ma.getmaskarray(x) | np.ma.getmaskarray(y))
            xx = np.ma.filled(x, 0).astype(int)
            yy = np.ma.filled(y, 0).astype(int)
            valid &= (xx >= 0) & (xx < binary.shape[1]) & (yy >= 0) & (yy < binary.shape[0])
            sample = np.full(lon.shape, np.nan, dtype=np.float32)
            sample[valid] = binary[yy[valid], xx[valid]]
            samples.append(sample)
    stack = np.stack(samples)
    n = np.isfinite(stack).sum(axis=0)
    good = n >= 7
    if good.mean() < .75:
        raise ValueError("Insufficient valid CLM coverage over France")
    grid = np.full(lon.shape, 255, dtype=np.uint8)
    grid[good] = np.rint(100*np.nansum(stack, axis=0)[good]/n[good]).astype(np.uint8)
    return grid, float(good.mean())

def product_end(product):
    name = str(product)
    matches = re.findall(r"_(\d{14})_(\d{14})_", name)
    if not matches:
        raise ValueError("CLM sensing timestamps not recognised")
    a,b=matches[-1]
    start,end=[dt.datetime.strptime(v,"%Y%m%d%H%M%S").replace(tzinfo=UTC) for v in (a,b)]
    if not dt.timedelta(minutes=5) <= end-start <= dt.timedelta(minutes=15):
        raise ValueError("Invalid CLM sensing interval")
    return end

def collect(now=None):
    import eumdac
    now = now or dt.datetime.now(UTC)
    key, secret = [os.environ.get(k, "").strip() for k in ("EUMETSAT_CONSUMER_KEY","EUMETSAT_CONSUMER_SECRET")]
    if not key or not secret:
        raise RuntimeError("Existing EUMETSAT Actions credentials unavailable")
    datastore = eumdac.DataStore(eumdac.AccessToken((key,secret)))
    products = list(datastore.get_collection(COLLECTION).search(
        dtstart=(now-dt.timedelta(minutes=100)).replace(tzinfo=None),
        dtend=now.replace(tzinfo=None)))
    candidates = []
    for p in products:
        try:
            end = product_end(p)
            if dt.timedelta(0) <= now-end <= dt.timedelta(minutes=60):
                candidates.append((end,str(p),p))
        except ValueError:
            continue
    if not candidates:
        raise RuntimeError("No fresh official CLM product")
    end, name, product = max(candidates, key=lambda x:(x[0],x[1]))
    if OUT.exists():
        prev=json.loads(OUT.read_text())
        if prev.get("observation_utc","") >= iso(end):
            print("No newer CLM product; retaining existing publication")
            return
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)
        archive=root/"product.zip"
        with product.open() as stream, archive.open("wb") as target:
            shutil.copyfileobj(stream,target)
        if not zipfile.is_zipfile(archive):
            raise ValueError("Unexpected EUMETSAT product format")
        with zipfile.ZipFile(archive) as z:
            files=[f for f in z.infolist() if f.filename.lower().endswith(".nc") and "CLM" in f.filename.upper()]
            if len(files)!=1 or files[0].file_size > 250_000_000:
                raise ValueError("Expected one bounded FCI CLM NetCDF file")
            path=root/Path(files[0].filename).name
            with z.open(files[0]) as src,path.open("wb") as dst:
                shutil.copyfileobj(src,dst)
        grid, coverage = decode(path)
    doc={"schema":1,"source":"EUMETSAT MTG FCI CLM","collection":COLLECTION,
         "observation_utc":iso(end),"generated_utc":iso(now),"lon0":LON0,"lat0":LAT0,
         "step":STEP,"nx":NX,"ny":NY,"missing":255,"coverage":round(coverage,3),
         "method":"fraction of valid cloud-detected samples in local neighborhood; not octas",
         "grid_b64":base64.b64encode(grid.tobytes()).decode("ascii")}
    OUT.parent.mkdir(exist_ok=True,parents=True)
    tmp=OUT.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc,separators=(",",":")),encoding="utf-8")
    tmp.replace(OUT)
    print("MTG CLM ready",doc["observation_utc"],"valid fraction",doc["coverage"])

def self_test():
    sample=np.array([0,1,2,3,4,5,6,7,8,9])
    labels="not_processed clear cloud_contaminated cloud_filled dust_contaminated dust_filled ash_contaminated ash_filled clear_snow_ice undefined"
    values=classify(sample,sample,labels)
    assert values[1]==0 and values[2]==1 and values[3]==1
    assert np.isnan(values[[0,4,5,6,7,8,9]]).all()
    observed_labels=["Not processed (no or corrupt data)","Cloud free (no cloud, snow or ice)","Cloud contaminated (partial or semitransparent cloud)","Cloud filled (opaque cloud filled)","Dust contaminated","Dust filled (opaque)","Ash contaminated","Ash filled (opaque)","Snow or ice contaminated","Undefined"]
    assert np.allclose(classify(sample,sample,observed_labels),values,equal_nan=True)
    assert product_end("X_20261209100000_20261209101000_N") == dt.datetime(2026,12,9,10,10,tzinfo=UTC)
    print("CLM category and time tests passed")

if __name__=="__main__":
    import sys
    if "--self-test" in sys.argv:
        self_test()
    else:
        try:
            collect()
        except Exception as exc:
            print("CLM collection failed:",type(exc).__name__,re.sub(r"https?://[^\s]+","[URL]",str(exc))[:1800],file=sys.stderr)
            raise SystemExit(1)
