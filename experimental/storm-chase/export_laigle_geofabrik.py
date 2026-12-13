#!/usr/bin/env python3
"""Extract a bounded pre-event OSM road graph, from public Geofabrik snapshots."""
import hashlib,json,requests,osmium
from pathlib import Path
BASE="https://download.geofabrik.de/europe/france/"
DATE="260101"
REGIONS=("basse-normandie","haute-normandie")
B=(.35,48.5,.95,49.0)
CLASSES=set("primary secondary tertiary unclassified residential primary_link secondary_link tertiary_link".split())
ways={}
session=requests.Session()
class Roads(osmium.SimpleHandler):
    def way(self,w):
        t=w.tags
        if t.get("highway") not in CLASSES or any(t.get(k) in ("private","no") for k in ("access","motor_vehicle","motorcar")):return
        oneway=t.get("oneway","no")
        if oneway not in ("yes","1","true","no","0","false","-1"):return
        if not all(n.location.valid() for n in w.nodes):return
        pts=[[round(n.lon,6),round(n.lat,6)] for n in w.nodes]
        if len(pts)<2 or max(p[0] for p in pts)<B[0] or min(p[0] for p in pts)>B[2] or max(p[1] for p in pts)<B[1] or min(p[1] for p in pts)>B[3]:return
        obj={"id":w.id,"nodes":[n.ref for n in w.nodes],"geometry":pts,"highway":t["highway"],"name":t.get("name",t.get("ref","")),"oneway":oneway,"junction":t.get("junction","")}
        if w.id in ways:
            assert ways[w.id]==obj, "inconsistent duplicate way"
        ways[w.id]=obj
def download(region):
    name=f"{region}-{DATE}.osm.pbf"; url=BASE+name
    m=session.get(url+".md5",timeout=30);m.raise_for_status()
    expected=m.text.strip().split()[0].lower()
    assert len(expected)==32 and all(c in "0123456789abcdef" for c in expected)
    p=Path(name);h=hashlib.md5();size=0
    with session.get(url,stream=True,timeout=(20,90)) as r:
        print("Geofabrik",region,"HTTP",r.status_code,flush=True);r.raise_for_status()
        with p.open("wb") as f:
            for chunk in r.iter_content(1024*1024):
                if not chunk:continue
                size+=len(chunk);assert size<250_000_000
                h.update(chunk);f.write(chunk)
    assert h.hexdigest()==expected and size>1_000_000
    print("Verified PBF",region,size,flush=True)
    Roads().apply_file(str(p),locations=True,idx="flex_mem")
    p.unlink()
for region in REGIONS:download(region)
assert 100<len(ways)<30000
out={"schema":1,"case":"laigle-20260814-15","source":"OpenStreetMap contributors","provider":"Geofabrik","license":"ODbL 1.0","license_url":"https://www.openstreetmap.org/copyright","snapshot_label":"2026-01-01","snapshot_precision":"dated regional extract, not exact event date","bounds_wsen":list(B),"ways":list(ways.values()),"limitations":"Partial pre-event road network, Basse/Haute-Normandie only, no turn restrictions, closures or navigation guarantees. Virtual simulation only."}
p=Path("laigle-roads");p.mkdir(exist_ok=True)
(p/"roads.json").write_text(json.dumps(out,separators=(",",":"),ensure_ascii=False))
print("Validated road ways",len(ways),"vertices",sum(len(w["nodes"]) for w in ways.values()),"bytes",(p/"roads.json").stat().st_size,flush=True)
