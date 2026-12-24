#!/usr/bin/env python3
"""Build a static, 16-tile shaded relief pyramid in KFS's existing France projection.
Uses real Mapzen public terrain tiles (z9), cached in one build, not a rescaled DEM.
Preserves the original KFS atlas colours and coordinates. No calls from site visitors
to source providers. Output is immutable and separately staged from the original atlas.
"""
import io, json, math, hashlib, urllib.request, time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import numpy as np
from PIL import Image, ImageFilter
from scipy.ndimage import map_coordinates, gaussian_filter
ROOT=Path("assets/atlas/france-regional-v1")
BASE_URL="https://raw.githubusercontent.com/almet27/kfs-meteo-cartes/fa0585a7b35dc4f971d229a6721bee45dd1665e7/assets/atlas/kfs-atlas-france-hd-v2.jpg"
BASE_SHA="e813f387a27eb2e61e7f5d909f0dbb44d6d076e5e803afb6af78fe485abc1b85"
Z=9;N=256*2**Z;GRID=4;SIZE=1536;W=730.;H=735.;WEST=-5.8;NORTH=51.6
ATTR="Mapzen Terrain Tiles, terrain Europe: Copernicus data and information funded by the European Union (EU-DEM); SRTM/NASA/USGS; NOAA ETOPO; original atlas NOAA/Natural Earth/NASA GIBS"
def read(url,max_bytes=2_000_000):
    with urllib.request.urlopen(urllib.request.Request(url,headers={"User-Agent":"KFS cartographic relief builder"}),timeout=30) as r:
        b=r.read(max_bytes+1)
    if len(b)>max_bytes or len(b)<100:raise ValueError("Invalid raster size")
    return b
def mx(lon):return (lon+180)/360*N
def my(lat):
    return (1-np.arcsinh(np.tan(np.deg2rad(lat)))/np.pi)*N/2
def source_tile(p):
    x,y=p
    url=f"https://elevation-tiles-prod.s3.amazonaws.com/terrarium/{Z}/{x}/{y}.png"
    for attempt in range(2):
        try:
            b=read(url);im=Image.open(io.BytesIO(b)).convert("RGB")
            if im.size!=(256,256):raise ValueError("source tile dimensions")
            a=np.asarray(im,dtype=np.float32)
            return x,y,a[:,:,0]*256+a[:,:,1]+a[:,:,2]/256-32768
        except Exception:
            if attempt==1:raise
            time.sleep(1)
def main():
    raw=read(BASE_URL,3_000_000)
    if hashlib.sha256(raw).hexdigest()!=BASE_SHA:raise ValueError("Base atlas checksum")
    base=Image.open(io.BytesIO(raw)).convert("RGB")
    if min(base.size)<1400:raise ValueError("Atlas resolution")
    x0=int(mx(WEST)//256)-1;x1=int(mx(WEST+W/46)//256)+1
    y0=int(my(NORTH)//256)-1;y1=int(my(NORTH-H/65)//256)+1
    if (x1-x0+1)*(y1-y0+1)>1000:raise ValueError("Unexpected source domain")
    mosaic=np.full(((y1-y0+1)*256,(x1-x0+1)*256),np.nan,dtype=np.float32)
    jobs=[(x,y) for y in range(y0,y1+1) for x in range(x0,x1+1)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        for i,(x,y,a) in enumerate(pool.map(source_tile,jobs)):
            yy=(y-y0)*256;xx=(x-x0)*256;mosaic[yy:yy+256,xx:xx+256]=a
            if (i+1)%100==0:print("Retrieved",i+1,"/",len(jobs),flush=True)
    if not np.isfinite(mosaic).all():raise ValueError("Missing height tiles")
    ROOT.mkdir(parents=True,exist_ok=True)
    manifest={"schema":1,"projection":{"west":WEST,"north":NORTH,"x_per_degree":46,"y_per_degree":65,"viewbox":[0,0,W,H]},
      "source_zoom":Z,"source":"Mapzen Terrain Tiles (public AWS Open Data)","attribution":ATTR,"tiles":[]}
    overlap=12  # extra output pixels, neighbours overlap to avoid edge artefacts
    for iy in range(GRID):
      for ix in range(GRID):
        x0p=ix*W/GRID;y0p=iy*H/GRID
        x1p=(ix+1)*W/GRID;y1p=(iy+1)*H/GRID
        dx=W/(GRID*SIZE);dy=H/(GRID*SIZE)
        x0q=max(0,x0p-overlap*dx);y0q=max(0,y0p-overlap*dy)
        x1q=min(W,x1p+overlap*dx);y1q=min(H,y1p+overlap*dy)
        nx=round((x1q-x0q)/dx);ny=round((y1q-y0q)/dy)
        xs=x0q+(np.arange(nx)+.5)*(x1q-x0q)/nx
        ys=y0q+(np.arange(ny)+.5)*(y1q-y0q)/ny
        lons=WEST+xs/46;lats=NORTH-ys/65
        xx=mx(lons)-x0*256-.5;yy=my(lats)-y0*256-.5
        a=np.meshgrid(yy,xx,indexing="ij")
        dem=map_coordinates(mosaic,a,order=1,mode="nearest").astype(np.float32)
        metres_x=(111320*np.cos(np.deg2rad(lats))*(x1q-x0q)/nx/46)[:,None]
        metres_y=111132*(y1q-y0q)/ny/65
        gx=np.gradient(dem,axis=1)/metres_x;gy=np.gradient(dem,axis=0)/metres_y
        # Sun from northwest, moderate vertical exaggeration, high-frequency relief only.
        gx*=2.0;gy*=2.0
        shade=(.75+.47*gx-.47*gy)/np.sqrt(1+gx*gx+gy*gy)
        detail=np.clip(shade-gaussian_filter(shade,3.8),-.35,.35)
        land=gaussian_filter((dem>2).astype(np.float32),1.)
        multiplier=1+detail*.88*land
        crop=base.transform((nx,ny),Image.Transform.EXTENT,(x0q/W*base.width,y0q/H*base.height,x1q/W*base.width,y1q/H*base.height),resample=Image.Resampling.BICUBIC)
        rgb=np.asarray(crop,dtype=np.float32);rgb=np.clip(rgb*multiplier[:,:,None],0,255).astype(np.uint8)
        out=Image.fromarray(rgb)
        name=f"r{iy}c{ix}.jpg";path=ROOT/name
        out.save(path,"JPEG",quality=82,optimize=True,progressive=True)
        b=path.read_bytes()
        if len(b)>1_800_000 or len(b)<20000:raise ValueError("Tile size invalid")
        manifest["tiles"].append({"zone":f"r{iy}c{ix}","file":name,"extent":[round(x0q,6),round(y0q,6),round(x1q-x0q,6),round(y1q-y0q,6)],"width":nx,"height":ny,"bytes":len(b),"sha":hashlib.sha256(b).hexdigest()})
        print(name,len(b),nx,ny,"elevation range",round(float(dem.min())),round(float(dem.max())),flush=True)
    if len(manifest["tiles"])!=16:raise ValueError("Atlas incomplete")
    (ROOT/"manifest.json").write_text(json.dumps(manifest,separators=(",",":")))
if __name__=="__main__":main()
