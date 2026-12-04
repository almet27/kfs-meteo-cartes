#!/usr/bin/env python3
"""Assemble actual forecast PNGs into side-by-side comparisons, no fabricated model fields."""
from pathlib import Path
from datetime import datetime, timezone
import json
from PIL import Image, ImageOps, ImageDraw, ImageFont

ROOT=Path("forecast-maps/europe")
STEPS=[24,48,72,120,168,240,360]
FIELDS={"t850":"Température à 850 hPa","z500_msl":"Géopotentiel 500 hPa + pression au sol",
        "wind10m":"Vent à 10 m (km/h)","precip6h":"Précipitations totales sur 6 h (pluie + neige)",
        "rain6h":"Pluie 6 h (GFS estimation, ECMWF données séparées)",
        "snow6h":"Neige / précipitations gelées 6 h (GFS estimation, ECMWF données séparées)"}
MODELS=[("gfs","GFS"),("aigfs","AIGFS"),("ifs","ECMWF IFS"),("aifs-single","ECMWF AIFS")]
SOURCES={"gfs":"noaa-metadata.json","aigfs":"noaa-metadata.json","ifs":"metadata.json","aifs-single":"metadata.json"}
manifest={f:json.loads((ROOT/f).read_text(encoding="utf-8")) for f in set(SOURCES.values())}
# GraphCast is a separate 10-day NOAA/CIRA forecast; add only verified, recent fields.
graphcast_path=ROOT/"graphcast-metadata.json"
if graphcast_path.is_file():
    try:
        gc=json.loads(graphcast_path.read_text(encoding="utf-8"))
        age=(datetime.now(timezone.utc)-datetime.fromisoformat(gc["run_utc"])).total_seconds()
        if 0<=age<=36*3600 and gc.get("maps",{}).get("graphcast"):
            manifest["graphcast-metadata.json"]=gc
            SOURCES["graphcast"]="graphcast-metadata.json"
    except (ValueError,TypeError,KeyError,OSError):
        pass
result={"generated_utc":datetime.now(timezone.utc).isoformat(),"maps":{},"models":[key for key,_ in MODELS]+(["graphcast"] if "graphcast" in SOURCES else []),"runs_by_map":{},"errors":{}}
NAVY="#0b2444"
WHITE="#f4f8ff"
STYLE_VERSION="kfs-compare-dark-v1"
result["style"]=STYLE_VERSION
TILE_W,TILE_H=875,660
TITLE_H=54
fontfile="/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
font=ImageFont.truetype(fontfile,19) if Path(fontfile).exists() else ImageFont.load_default()
header=ImageFont.truetype(fontfile,24) if Path(fontfile).exists() else ImageFont.load_default()
for step in STEPS:
    for field,label in FIELDS.items():
        panels=[]
        successes=0
        used_runs={}
        active_models=list(MODELS)
        if "graphcast" in SOURCES and step<=240 and field in ("t850","z500_msl","wind10m","precip6h"):
            gc=manifest[SOURCES["graphcast"]]["maps"]["graphcast"].get(str(step),{})
            if gc.get(field) and (ROOT/Path(gc[field]).name).is_file():
                active_models.append(("graphcast","GraphCast (IFS init.)"))
        for model,name in active_models:
            source=manifest[SOURCES[model]]
            path=source.get("maps",{}).get(model,{}).get(str(step),{})
            path=path.get(field) if isinstance(path,dict) else None
            tile=Image.new("RGB",(TILE_W,TILE_H),NAVY)
            d=ImageDraw.Draw(tile)
            run=source.get("runs_utc",{}).get(model,{}).get(str(step),source.get("run_utc",""))
            try:
                when=datetime.fromisoformat(run.replace("Z","+00:00"))
                cycle="RUN "+when.strftime("%HZ du %d/%m/%Y")
            except (ValueError,TypeError):
                cycle="RUN indisponible"
            d.rectangle((0,0,TILE_W,TITLE_H),fill="#14375a")
            d.text((15,10),f"{name} • +{step} h",font=header,fill="white")
            d.text((TILE_W-340,16),cycle,font=font,fill="#d9e2ed")
            if path and (ROOT/Path(path).name).is_file():
                try:
                    with Image.open(ROOT/Path(path).name) as im:
                        im=im.convert("RGB")
                        fit=ImageOps.contain(im,(TILE_W-12,TILE_H-TITLE_H-12),Image.Resampling.LANCZOS)
                        tile.paste(fit,((TILE_W-fit.width)//2,TITLE_H+6+(TILE_H-TITLE_H-fit.height-12)//2))
                        successes+=1
                        if run: used_runs[model]=run
                except Exception as e:
                    d.text((34,110),"Image non exploitable : "+str(e)[:70],font=font,fill="#ff9a9a")
            else:
                d.text((35,105),("Séparation pluie / neige non disponible pour AIGFS" if field in ("rain6h","snow6h") and model=="aigfs" else "Carte indisponible pour cette échéance"),font=font,fill="#ff9a9a")
                if model=="ifs" and step==360:d.text((35,145),"En attente du dernier run IFS 00Z/12Z à +360 h",font=font,fill="#b3c9da")
            panels.append(tile)
        if not successes:continue
        comparison=Image.new("RGB",(TILE_W*2,TILE_H*((len(panels)+1)//2)+84),NAVY)
        d=ImageDraw.Draw(comparison)
        d.rectangle((0,0,TILE_W*2,84),fill=NAVY)
        d.text((25,12),f"KFS MÉTÉO | Atlantique Nord · Groenland · Europe | +{step} h | {label}",font=header,fill=WHITE)
        d.text((25,47),("GFS/AIGFS : cumuls pluie + neige indifférenciés. Choisir Pluie ou Neige pour IFS/AIFS." if field=="precip6h" else "GFS : répartition indicative via CPOFP instantané. IFS/AIFS : cumuls séparés. AIGFS : non disponible." if field in ("rain6h","snow6h") else "RUN 00Z / 06Z / 12Z / 18Z indiqué pour chaque modèle — cycles parfois différents."),font=font,fill="#c5dbea")
        for i,tile in enumerate(panels):
            comparison.paste(tile,((i%2)*TILE_W,84+(i//2)*TILE_H))
        filename=f"compare-h{step:03}-{field}.png"
        comparison.save(ROOT/filename,optimize=True)
        result["maps"].setdefault(str(step),{})[field]={"path":"forecast-maps/europe/"+filename,"available":successes,"total":len(active_models)}
        result["runs_by_map"].setdefault(str(step),{})[field]=used_runs
(ROOT/"compare-metadata.json").write_text(json.dumps(result,indent=2,ensure_ascii=False),encoding="utf-8")
print(json.dumps({"maps":len(result["maps"]),"available_models_per_step":{k:{a:v["available"] for a,v in x.items()} for k,x in result["maps"].items()}},ensure_ascii=False))
