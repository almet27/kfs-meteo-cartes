"""Backfill compact station-day observations from official Météo-France archives.
Separate from live 2026 collection. One recent-year batch then historical department batches.
"""
import csv,gzip,io,json,math,time,urllib.error
from pathlib import Path
from datetime import date,datetime,timezone
from concurrent.futures import ThreadPoolExecutor
from build_mf_daily_archive import BASE,DEPS,FIELDS,fetch,val,put
ROOT=Path("climato/mf-history")
STATE=ROOT/"_progress.json"
RECENT=[2025]
OLDER=list(range(2020,2025))
def read(p):return json.loads(p.read_text())
def collect(dep,years,period,catalog):
    url=BASE+f"BASE/QUOT/Q_{dep}_{period}_RR-T-Vent.csv.gz"
    wanted={str(y) for y in years}
    out={}
    try:
        with fetch(url) as f:
            for r in csv.DictReader(io.TextIOWrapper(gzip.GzipFile(fileobj=f),encoding="utf-8-sig"),delimiter=";"):
                day=r.get("AAAAMMJJ","");sid=r.get("NUM_POSTE","")
                if len(day)!=8 or day[:4] not in wanted or sid not in catalog:continue
                try: day_iso=date(int(day[:4]),int(day[4:6]),int(day[6:])).isoformat()
                except ValueError:continue
                tn,tx,tm,rr=[val(r,k) for k in ("TN","TX","TM","RR")]
                if tm is None:tm=val(r,"TNTXM")
                gust,gh=val(r,"FXI"),val(r,"HXI")
                if gust is None:gust,gh=val(r,"FXI3S"),val(r,"HXI3S")
                wind=val(r,"FFM")
                values=[tn,tx,tm,rr if rr is not None and rr>=0 else None,gust*3.6 if gust is not None and 0<=gust<=150 else None,wind*3.6 if wind is not None and 0<=wind<=100 else None,str(int(gh)).zfill(4) if gh is not None and 0<=gh<=2359 and int(gh)%100<60 else None]
                if any(v is not None for v in values[:6]):out.setdefault((int(day[:4]),sid),{})[day_iso]=[round(v,2) if isinstance(v,float) else v for v in values]
        if not out:raise ValueError("No valid observations")
        return dep,out,None
    except Exception as e:return dep,{},str(e)[:200]
def main():
    ROOT.mkdir(parents=True,exist_ok=True)
    state=read(STATE) if STATE.exists() else {"schema":1,"recent":[],"historical":[]}
    for key in ("recent","historical"):
        state[key]=sorted(set(state[key]) & set(DEPS))
    with fetch(BASE+"REF_STATION/liste_fiches_clim.geojson") as f:geo=json.load(f)
    catalog={}
    for f in geo["features"]:
        try:
            sid=str(f["properties"]["num"]).zfill(8);lon,lat=f["geometry"]["coordinates"][:2]
            if len(sid)==8 and sid.isdigit() and -6<=lon<=10 and 41<=lat<=52:catalog[sid]=(f["properties"].get("nom",sid),lon,lat)
        except (KeyError,ValueError,TypeError):pass
    if len(catalog)<400:raise ValueError("Station catalogue incomplete")
    phase="recent" if len(state["recent"])<len(DEPS) else "historical"
    years=RECENT if phase=="recent" else OLDER
    period="latest-2025-2026" if phase=="recent" else "previous-1950-2024"
    order=sorted(DEPS,key=lambda d:(d not in ("61","27","28","14","76","50","72","53"),d))
    pending=[d for d in order if d not in state[phase]]
    if not pending:
        print("Backfill complete",flush=True);return
    # One source file per department; process historical years together to avoid re-downloading.
    batch=pending[:16 if phase=="recent" else 4]
    stamp=datetime.now(timezone.utc).isoformat()
    indices={}
    for y in years:
        p=ROOT/str(y)/"index.json"
        indices[y]={s["id"]:s for s in read(p)["stations"]} if p.exists() else {}
    with ThreadPoolExecutor(max_workers=2) as pool:
        for dep,records,error in pool.map(lambda d:collect(d,years,period,catalog),batch):
            if error:
                print("SOURCE_ERROR",dep,error,flush=True)
                continue
            for (year,sid),days in sorted(records.items()):
                path=ROOT/str(year)/(sid+".json")
                old=read(path) if path.exists() else None
                if old and (old.get("station")!=sid or old.get("year")!=year or old.get("fields")!=FIELDS):raise ValueError("Existing archive incompatible")
                merged={r[0]:r[1:] for r in (old or {}).get("rows",[])}
                merged.update(days)
                rows=[[day,*v] for day,v in sorted(merged.items())]
                months=[[0]*6 for _ in range(12)]
                for day,*v in rows:
                    for i,x in enumerate(v[:6]):
                        if x is not None:months[int(day[5:7])-1][i]+=1
                name,lon,lat=catalog[sid]
                put(path,dict(schema=1,station=sid,year=year,fields=FIELDS,generated_at=stamp,rows=rows))
                indices[year][sid]=dict(id=sid,name=name,lon=lon,lat=lat,months=months,first=rows[0][0],last=rows[-1][0])
            state[phase].append(dep)
            print("COLLECTED",phase,dep,len(records),"station-years",sum(len(x) for x in records.values()),"days",flush=True)
    for year in years:
        stations=sorted(indices[year].values(),key=lambda s:s["id"])
        put(ROOT/str(year)/"index.json",dict(schema=1,year=year,generated_at=stamp,fields=FIELDS[:6],complete=len(state[phase])==len(DEPS),departments=sorted(state[phase]),stations=stations))
    state["updated_utc"]=stamp
    state["total_departments"]=len(DEPS)
    state["years"]=RECENT+OLDER
    put(STATE,state)
    print("PROGRESS",phase,len(state[phase]),"/",len(DEPS),flush=True)
if __name__=="__main__":main()
