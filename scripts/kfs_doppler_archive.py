"""Bounded research archive of original MF PAG/PAM files. Not a warning feed.
Input is the already fetched/decoded diagnostic run. Do not call public alert APIs.
Archive independently of rotation detection (strong reflectivity and daily controls).
Previous ledger comes from the preceding successful diagnostic artifact; quota is
best-effort, not a guaranteed storage or cost limit if that artifact is missing.
"""
import gzip, hashlib, json, os, pathlib, re, urllib.parse, urllib.request
from datetime import datetime,timezone,timedelta

ROOT=pathlib.Path("doppler-probe")
OUT=ROOT/"archive"
DAY_LIMIT=32*1024*1024
RUN_LIMIT=4*1024*1024
FILE_LIMIT=3*1024*1024
BASE="https://public-api.meteofrance.fr/public/DPRadar/v1/"
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None
opener=urllib.request.build_opener(NoRedirect())
def get(url,limit=FILE_LIMIT):
    p=urllib.parse.urlparse(url)
    if p.scheme!="https" or p.hostname!="public-api.meteofrance.fr" or p.username or p.password:raise ValueError("unexpected host")
    req=urllib.request.Request(url,headers={"apikey":os.environ["METEOFRANCE_API_KEY"],"User-Agent":"KFS-Meteo-Research-Archive"})
    with opener.open(req,timeout=15) as r:data=r.read(limit+1)
    if len(data)>limit:raise ValueError("size limit")
    return data
def stamp(s):
    return datetime.fromisoformat(s.replace("Z","+00:00")).astimezone(timezone.utc)
def key(product,station,sweep,time):
    return "|".join((product,str(station),str(sweep),stamp(time).isoformat()))
def safe(s):
    return re.sub(r"[^A-Za-z0-9_-]","_",str(s))[:64]
def select(reports,now):
    # Any candidate or independently measured area of strong reflectivity.
    # Also deterministic calm/control window so misses can be evaluated.
    reasons={}
    for r in reports:
        t=stamp(r["catalog_time"])
        if not -60<=(now-t).total_seconds()<=2700:continue
        why=[]
        if r.get("candidate_gate_indices") or r.get("v2_coordinates"):why.append("rotation_candidate_unvalidated")
        if r.get("reflectivity_ge40_count",0)>=12:why.append("strong_echo_independent")
        if t.hour==0 and t.minute<15:why.append("daily_control")
        if os.getenv("GITHUB_EVENT_NAME") in ("push","workflow_dispatch") and r["station"]=="57":why.append("manual_control")
        if why:reasons.setdefault(r["station"],set()).update(why)
    result=[]
    for r in reports:
        if r["station"] not in reasons:continue
        if not -60<=(now-stamp(r["catalog_time"])).total_seconds()<=2700:continue
        why=sorted(reasons[r["station"]])
        priority=0 if "rotation_candidate_unvalidated" in why else 1 if "strong_echo_independent" in why else 2
        result.append((priority,r,why))
    return sorted(result,key=lambda x:(x[0],-stamp(x[1]["catalog_time"]).timestamp(),x[1]["station"],x[1]["elevation_deg"]))
def main():
    now=datetime.now(timezone.utc);day=now.date().isoformat()
    report=json.loads((ROOT/"report.json").read_text())
    prev={}
    try:prev=json.loads(pathlib.Path("previous-doppler/archive-ledger.json").read_text())
    except Exception:pass
    old=prev.get("seen",{})
    seen={k:v for k,v in old.items() if isinstance(v,str) and (now-stamp(v)).total_seconds()<7200}
    daily=int(prev.get("daily_bytes",0)) if prev.get("day")==day else 0
    control_day=set(prev.get("control_stations",[])) if prev.get("day")==day else set()
    OUT.mkdir(exist_ok=True)
    items=[];skips=[];used=0
    def save(product,r,payload,why):
        nonlocal used,daily
        k=key(product,r["station"],r["sweep"],r["catalog_time"])
        if k in seen:return False
        if payload[:2]==b"\x1f\x8b":
            # Preserve compressed transport bytes; verify BUFR prefix without
            # expanding the full stream in memory.
            import io
            with gzip.GzipFile(fileobj=io.BytesIO(payload)) as f:prefix=f.read(4)
            if prefix!=b"BUFR":raise ValueError("not BUFR")
            blob=payload
        else:
            if not payload.startswith(b"BUFR"):raise ValueError("not BUFR")
            blob=gzip.compress(payload,compresslevel=6,mtime=0)
        if len(blob)>FILE_LIMIT or used+len(blob)>RUN_LIMIT or daily+len(blob)>DAY_LIMIT:
            skips.append({"product":product,"key":k,"reason":"archive_budget"});return False
        name=safe(product)+"-"+safe(r["station"])+"-"+safe(r["sweep"])+"-"+stamp(r["catalog_time"]).strftime("%Y%m%dT%H%M%SZ")+".bufr.gz"
        (OUT/name).write_bytes(blob)
        items.append({"product":product,"station":r["station"],"sweep":r["sweep"],"catalog_time":r["catalog_time"],"file":name,"compressed_bytes":len(blob),"sha256":hashlib.sha256(blob).hexdigest(),"selection":why,**{k:r[k] for k in ("scan_time_utc","elevation_deg","radar_lat","radar_lon") if k in r and product=="PAG"}})
        seen[k]=now.isoformat();used+=len(blob);daily+=len(blob);return True
    saved=[]
    for _,r,why in select(report["reports"],now):
        if why==["daily_control"] and r["station"] in control_day:continue
        try:
            if save("PAG",r,(ROOT/r["name"]).read_bytes(),why):saved.append((r,why))
        except Exception as e:skips.append({"product":"PAG","station":r["station"],"reason":type(e).__name__})
    # Pair PAM strictly by station, antenna sweep and catalog timestamp.
    # Do not attach PAG geometry or pretend PAM is available if not retrieved.
    by_station={}
    for r,why in saved:by_station.setdefault(r["station"],[]).append((r,why))
    for station,pairs in by_station.items():
        if used>=RUN_LIMIT or daily>=DAY_LIMIT:break
        try:
            catalog=json.loads(get(BASE+"stations/"+station+"/observations/PAM",1000000))
            links={}
            for l in catalog.get("links",[]):
                if not l.get("rel","").endswith("/data") or "/produit" not in l.get("href","") or not l.get("validity_time"):continue
                url=urllib.parse.urljoin(BASE,l["href"]);p=urllib.parse.urlparse(url)
                sweep=urllib.parse.parse_qs(p.query).get("tour_antenne",["unknown"])[0]
                links[key("PAM",station,sweep,l["validity_time"])]=url
            for r,why in pairs:
                k=key("PAM",station,r["sweep"],r["catalog_time"])
                if k in seen:continue
                if k not in links:skips.append({"product":"PAM","key":k,"reason":"matching_product_not_available"});continue
                if used>=RUN_LIMIT or daily>=DAY_LIMIT:break
                try:save("PAM",r,get(links[k]),why)
                except Exception as e:skips.append({"product":"PAM","key":k,"reason":type(e).__name__})
        except Exception as e:skips.append({"product":"PAM","station":station,"reason":type(e).__name__})
    for r,why in saved:
        if "daily_control" in why:control_day.add(r["station"])
    manifest={"schema":1,"source":"Météo-France DPRadar","created_utc":now.isoformat(),"research_only":True,"publication_allowed":False,"items":items,"skips":skips,"bytes":used,"daily_bytes":daily,"run_limit_bytes":RUN_LIMIT,"daily_limit_bytes":DAY_LIMIT,"ledger_restored":bool(prev)}
    (ROOT/"archive-ledger.json").write_text(json.dumps({"day":day,"daily_bytes":daily,"control_stations":sorted(control_day),"seen":seen},indent=2))
    if items:(OUT/"manifest.json").write_text(json.dumps(manifest,indent=2))
    (ROOT/"archive-summary.json").write_text(json.dumps(manifest,indent=2))
    print("Doppler archive summary",json.dumps({"PAG":sum(i["product"]=="PAG" for i in items),"PAM":sum(i["product"]=="PAM" for i in items),"bytes":used,"daily_bytes":daily,"skips":skips,"ledger_restored":bool(prev)}))
if __name__=="__main__":main()
