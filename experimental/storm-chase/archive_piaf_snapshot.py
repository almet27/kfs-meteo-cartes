#!/usr/bin/env python3
"""Archive original KFS PIAF display frames; never reconstruct historical runs."""
import hashlib,io,json,re,requests
from pathlib import Path
from datetime import datetime,timezone,timedelta
from PIL import Image
BASE="https://kfs-meteo.fr/api/piaf/"
def dt(s):
    t=datetime.fromisoformat(s.replace("Z","+00:00"))
    assert t.tzinfo is not None
    return t.astimezone(timezone.utc)
def stamp(t):return t.strftime("%Y%m%d%H%M")
s=requests.Session()
started=datetime.now(timezone.utc)
r=s.get(BASE+"index.json",timeout=(15,35));print("PIAF manifest HTTP",r.status_code,flush=True);r.raise_for_status()
m=r.json();run=dt(m["run_utc"])
assert m["schema"]==1 and m["width"]==730 and m["height"]==735 and m["projection"]=="KFS-stations-730x735-v2"
assert started-timedelta(minutes=25)<=run<=started+timedelta(minutes=1)
assert isinstance(m["frames"],list) and 1<=len(m["frames"])<=36
rows=[];seen=set()
out=Path("piaf-snapshot");out.mkdir(exist_ok=True)
for f in m["frames"]:
    v=dt(f["valid_utc"]);lead=f["lead_minutes"];file=f["file"]
    assert isinstance(lead,int) and 5<=lead<=180 and lead%5==0 and v==run+timedelta(minutes=lead) and lead not in seen
    assert file in (f"map-{stamp(run)}-{stamp(v)}.png",f"wcs-map-{stamp(run)}-{stamp(v)}.png")
    seen.add(lead)
    if lead not in (15,30,45,60,90,120,150,180):continue
    q=s.get(BASE+"cached/"+file,timeout=(15,35));q.raise_for_status()
    assert 0<len(q.content)<=5_000_000
    im=Image.open(io.BytesIO(q.content));assert im.format=="PNG" and im.size==(730,735);im.load()
    observed=datetime.now(timezone.utc)
    assert observed<v, "frame already valid; not a prospective capture"
    (out/file).write_bytes(q.content)
    rows.append({"file":file,"valid_utc":v.isoformat(),"lead_minutes":lead,"captured_utc":observed.isoformat(),"sha256":hashlib.sha256(q.content).hexdigest(),"bytes":len(q.content)})
    print("Validated original forecast",lead,"min",len(q.content),"bytes",flush=True)
assert rows,"no eligible forecast"
manifest={"schema":1,"mode":"archived_original_forecast","source":"Météo-France PIAF via KFS cached render","render":m.get("render"),"run_utc":run.isoformat(),"available_utc":max(f["captured_utc"] for f in rows),"width":730,"height":735,"projection":m["projection"],"frames":sorted(rows,key=lambda x:x["lead_minutes"]),"limitations":"Archived KFS rendered imagery, not raw numerical fields. Original operational availability unknown; use verified capture timestamp. No August 2026 reconstruction."}
(out/"manifest.json").write_text(json.dumps(manifest,separators=(",",":"),ensure_ascii=False))
print("Validated PIAF snapshot",stamp(run),len(rows),"forecast frames",flush=True)
