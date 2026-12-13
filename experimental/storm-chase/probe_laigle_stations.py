#!/usr/bin/env python3
"""Qualify official historical six-minute rain station measurements for replay."""
import requests,re,csv,gzip,io,json
from datetime import datetime,timezone
from pathlib import Path
from urllib.parse import urlparse
START="202608141600";END="202608150600"
BOUNDS=[-1,47.5,2.5,50]
DEPTS={"27","28","61","72"}
def main():
    ses=requests.Session()
    r=ses.get("https://www.data.gouv.fr/api/1/datasets/donnees-climatologiques-de-base-6-minutes/",timeout=30);r.raise_for_status()
    resources=r.json()["resources"]
    candidates=[]
    for res in resources:
        title=res.get("title","")
        match=re.search(r"departement[_ -](\d{2})",title,re.I)
        if match and match[1] in DEPTS and "2026" in title and res.get("format","").lower() in ("csv.gz","gz","csv"):
            candidates.append((match[1],res))
    print("Selected resources",[(d,r["title"]) for d,r in candidates],flush=True)
    assert candidates,"No 2026 departmental resources"
    geo=ses.get("https://meteofrance.s3.sbg.io.cloud.ovh.net/data/synchro_ftp/REF_STATION/liste_fiches_clim.geojson",timeout=60);geo.raise_for_status()
    stations={}
    for f in geo.json()["features"]:
        sid=str(f["properties"].get("num",""))
        lon,lat=map(float,f["geometry"]["coordinates"][:2])
        if BOUNDS[0]<=lon<=BOUNDS[2] and BOUNDS[1]<=lat<=BOUNDS[3]:
            stations[sid]={"lat":lat,"lon":lon,"name":str(f["properties"].get("nom",sid))}
    print("Station catalogue",len(stations),flush=True)
    result=[]
    for dep,res in candidates:
        try:
            u=res["url"];assert urlparse(u).scheme=="https"
            with ses.get(u,stream=True,timeout=(15,90)) as response:
                response.raise_for_status()
                raw=bytearray()
                for b in response.iter_content(1024*1024):
                    raw.extend(b)
                    if len(raw)>100_000_000:raise ValueError("Oversized department resource")
            stream=gzip.GzipFile(fileobj=io.BytesIO(raw)) if raw[:2]==b"\x1f\x8b" else io.BytesIO(raw)
            reader=csv.DictReader(io.TextIOWrapper(stream,encoding="utf-8-sig"),delimiter=";")
            print("Department",dep,"headers",reader.fieldnames,flush=True)
            assert {"NUM_POSTE","AAAAMMJJHHMN","RR","QRR"}.issubset(reader.fieldnames)
            for row in reader:
                t=row["AAAAMMJJHHMN"];sid=row["NUM_POSTE"]
                if not START<=t<=END or sid not in stations or not row["RR"]:continue
                try:mm=float(row["RR"]);q=row["QRR"]
                except (ValueError,TypeError):continue
                if not 0<=mm<=200:continue
                result.append({"station":sid,"at":datetime.strptime(t,"%Y%m%d%H%M").replace(tzinfo=timezone.utc).isoformat(),"rr_mm":mm,"quality_code":q})
        except Exception as exc:print("Skipped resource",dep,type(exc).__name__,flush=True)
    assert result,"No historical local rainfall rows"
    ids={r["station"] for r in result}
    print("Rows",len(result),"stations",len(ids),"quality codes",sorted({r["quality_code"] for r in result}),flush=True)
    print("Top six-minute values",sorted(result,key=lambda r:r["rr_mm"],reverse=True)[:5],flush=True)
    Path("laigle-stations-qualification.json").write_text(json.dumps({"schema":1,"case":"laigle-20260814-15","source":"Météo-France climatologie 6 minutes","status":"quality_codes_not_yet_interpreted","stations":{k:stations[k] for k in ids},"rows":result},separators=(",",":"),allow_nan=False))
if __name__=="__main__":main()
