#!/usr/bin/env python3
"""KFS France relief, matching the Normandy reference's Copernicus GLO-30 source.
Fixed 8x8 regional tiles, each 1536px; 30m source sampled ~100m for display.
Ocean and absent public DEM remain the original georeferenced atlas, not fabricated.
"""
import io, json, math, hashlib, urllib.request, time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import numpy as np
from PIL import Image
from scipy.ndimage import map_coordinates, gaussian_filter
import rasterio
from rasterio.enums import Resampling
ROOT=Path("assets/atlas/france-regional-v2")
BASE_URL="https://raw.githubusercontent.com/almet27/kfs-meteo-cartes/fa0585a7b35dc4f971d229a6721bee45dd1665e7/assets/atlas/kfs-atlas-france-hd-v2.jpg"
BASE_SHA="e813f387a27eb2e61e7f5d909f0dbb44d6d076e5e803afb6af78fe485abc1b85"
DEM="https://copernicus-dem-30m.s3.amazonaws.com/"
GRID=8;SIZE=1536;DEG=1200;W=730.;H=735.;WEST=-5.8;NORTH=51.6
LON0=-6;LON1=11;LAT0=40;LAT1=52
ATTR="Contains modified Copernicus DEM GLO-30 data; NOAA NCEI ETOPO 2022 / Natural Earth / NASA GIBS; cartographie KFS"
def read(url,max_bytes=12_000_000):
    with urllib.request.urlopen(urllib.request.Request(url,headers={"User-Agent":"KFS cartographic relief builder"}),timeout=45) as r:
        b=r.read(max_bytes+1)
    if len(b)>max_bytes or len(b)<100:raise ValueError("Invalid source size")
    return b
def tile_name(lat,lon):
    return f"Copernicus_DSM_COG_10_{'N' if lat>=0 else 'S'}{abs(lat):02d}_00_{'E' if lon>=0 else 'W'}{abs(lon):03d}_00_DEM"
def get_tile(job):
    lat,lon=job;name=tile_name(lat,lon)
    path=DEM+name+"/"+name+".tif"
    for attempt in range(2):
      try:
        # COG overview sampling avoids downloading full 30m files. The source
        # grid is geographically regular and the output is fixed per degree.
        with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif",GDAL_HTTP_TIMEOUT="45",GDAL_HTTP_MAX_RETRY="1"):
          with rasterio.open(path) as src:
            if src.crs.to_epsg()!=4326 or abs(src.bounds.left-lon)>.001 or abs(src.bounds.top-(lat+1))>.001:raise ValueError("Unexpected COG bounds")
            a=src.read(1,out_shape=(DEG,DEG),resampling=Resampling.bilinear,masked=True).filled(np.nan).astype(np.float32)
            if np.isfinite(a).mean()<.98:raise ValueError("Incomplete COG")
            return lat,lon,a
      except Exception as e:
        if attempt:raise RuntimeError(name+" "+str(e)[:160]) from e
        time.sleep(1)
def main():
    raw=read(BASE_URL,3_000_000)
    if hashlib.sha256(raw).hexdigest()!=BASE_SHA:raise ValueError("Base atlas checksum")
    base=Image.open(io.BytesIO(raw)).convert("RGB")
    listing=read(DEM+"tileList.txt").decode("utf-8")
    jobs=[(lat,lon) for lat in range(LAT0,LAT1) for lon in range(LON0,LON1) if tile_name(lat,lon) in listing]
    if len(jobs)<95:raise ValueError("Insufficient public Copernicus tiles")
    mosaic=np.zeros(((LAT1-LAT0)*DEG,(LON1-LON0)*DEG),dtype=np.float32)
    present=np.zeros(mosaic.shape,dtype=np.uint8)
    with ThreadPoolExecutor(max_workers=5) as pool:
      for i,(lat,lon,a) in enumerate(pool.map(get_tile,jobs)):
        yy=(LAT1-lat-1)*DEG;xx=(lon-LON0)*DEG
        mosaic[yy:yy+DEG,xx:xx+DEG]=np.nan_to_num(a)
        present[yy:yy+DEG,xx:xx+DEG]=np.isfinite(a)
        if (i+1)%10==0:print("Retrieved Copernicus",i+1,"/",len(jobs),flush=True)
    ROOT.mkdir(parents=True,exist_ok=True)
    manifest={"schema":2,"projection":{"west":WEST,"north":NORTH,"x_per_degree":46,"y_per_degree":65,"viewbox":[0,0,W,H]},
      "native_source":"Copernicus DEM GLO-30","native_source_m":30,"display_resolution_m_approx":108,"source_tiles":len(jobs),"attribution":ATTR,"tiles":[]}
    overlap=18
    for iy in range(GRID):
      for ix in range(GRID):
        x0=ix*W/GRID;y0=iy*H/GRID;x1=(ix+1)*W/GRID;y1=(iy+1)*H/GRID
        dx=W/(GRID*SIZE);dy=H/(GRID*SIZE)
        x0q=max(0,x0-overlap*dx);y0q=max(0,y0-overlap*dy)
        x1q=min(W,x1+overlap*dx);y1q=min(H,y1+overlap*dy)
        nx=round((x1q-x0q)/dx);ny=round((y1q-y0q)/dy)
        xs=x0q+(np.arange(nx)+.5)*(x1q-x0q)/nx;ys=y0q+(np.arange(ny)+.5)*(y1q-y0q)/ny
        lons=WEST+xs/46;lats=NORTH-ys/65
        xx=(lons-LON0)*DEG-.5;yy=(LAT1-lats)*DEG-.5
        a=np.meshgrid(yy,xx,indexing="ij")
        dem=map_coordinates(mosaic,a,order=1,mode="nearest").astype(np.float32)
        covered=map_coordinates(present,a,order=0,mode="nearest")>0
        metres_x=(111320*np.cos(np.deg2rad(lats))*(x1q-x0q)/nx/46)[:,None]
        metres_y=111132*(y1q-y0q)/ny/65
        gx=np.gradient(dem,axis=1)/metres_x;gy=np.gradient(dem,axis=0)/metres_y
        gx*=2.6;gy*=2.6
        shade=(.73+.50*gx-.50*gy)/np.sqrt(1+gx*gx+gy*gy)
        # Reconstruct the genuine terrain micro-detail, not the low-resolution
        # shadow already baked in the original atlas. Blend low/high scales.
        detail=np.clip(shade-gaussian_filter(shade,11),-.45,.45)
        land=gaussian_filter((covered&(dem>0)).astype(np.float32),1.)
        multiplier=1+detail*1.25*land
        crop=base.transform((nx,ny),Image.Transform.EXTENT,(x0q/W*base.width,y0q/H*base.height,x1q/W*base.width,y1q/H*base.height),resample=Image.Resampling.BICUBIC)
        rgb=np.asarray(crop,dtype=np.float32);rgb=np.clip(rgb*multiplier[:,:,None],0,255).astype(np.uint8)
        out=Image.fromarray(rgb)
        name=f"r{iy}c{ix}.jpg";path=ROOT/name
        out.save(path,"JPEG",quality=80,optimize=True,progressive=True)
        b=path.read_bytes()
        if len(b)>1_800_000 or len(b)<10000:raise ValueError("Tile size invalid")
        manifest["tiles"].append({"zone":f"r{iy}c{ix}","file":name,"extent":[round(x0q,6),round(y0q,6),round(x1q-x0q,6),round(y1q-y0q,6)],"width":nx,"height":ny,"bytes":len(b),"sha":hashlib.sha256(b).hexdigest(),"copernicus_coverage":round(float(covered.mean()),4)})
        print(name,len(b),nx,ny,"Copernicus coverage",round(float(covered.mean()),3),flush=True)
    if len(manifest["tiles"])!=64:raise ValueError("Atlas incomplete")
    (ROOT/"manifest.json").write_text(json.dumps(manifest,separators=(",",":")))
if __name__=="__main__":main()
