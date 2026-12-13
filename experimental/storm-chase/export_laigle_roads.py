#!/usr/bin/env python3
"""One bounded OSM extract for manual historical simulation; no live navigation."""
import json,requests
from pathlib import Path
bbox="48.5,0.35,49.0,0.95"
query='[out:json][timeout:60][date:"2026-08-14T16:00:00Z"];way["highway"~"^(primary|secondary|tertiary|unclassified|residential|primary_link|secondary_link|tertiary_link)$"]('+bbox+');out geom;'
r=requests.get("https://overpass.private.coffee/api/interpreter",params={"data":query},headers={"User-Agent":"KFS-Meteo-Experimental-Replay/1.0 (https://kfs-meteo.fr/storm-chase/)"},timeout=(15,100))
print("OSM historical extract HTTP",r.status_code,flush=True)
r.raise_for_status()
d=r.json()
assert not d.get("remark") and isinstance(d.get("elements"),list)
ways=[]
for w in d["elements"]:
    tags=w.get("tags",{})
    if tags.get("access") in ("private","no") or tags.get("motor_vehicle") in ("private","no") or tags.get("motorcar") in ("private","no"):continue
    nodes=w.get("nodes",[]);g=w.get("geometry",[])
    assert len(nodes)==len(g)
    if len(g)<2:continue
    ways.append({"id":w["id"],"nodes":nodes,"geometry":[[round(p["lon"],6),round(p["lat"],6)] for p in g],"highway":tags["highway"],"name":tags.get("name",tags.get("ref","")),"oneway":tags.get("oneway","no"),"junction":tags.get("junction","")})
assert 100<len(ways)<30000
out={"schema":1,"case":"laigle-20260814-15","source":"OpenStreetMap contributors","license":"ODbL 1.0","license_url":"https://www.openstreetmap.org/copyright","requested_snapshot_utc":"2026-08-14T16:00:00Z","bounds_wsen":[.35,48.5,.95,49.0],"ways":ways,"limitations":"Partial road classes; no turn restrictions, closures, emergency conditions or navigation guarantees. Virtual simulation only."}
p=Path("laigle-roads");p.mkdir(exist_ok=True)
(p/"roads.json").write_text(json.dumps(out,separators=(",",":"),ensure_ascii=False))
print("Validated road ways",len(ways),"vertices",sum(len(w["nodes"]) for w in ways),"bytes",(p/"roads.json").stat().st_size,flush=True)
