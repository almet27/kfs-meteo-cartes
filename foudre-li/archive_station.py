#!/usr/bin/env python3
"""KFS — pilotage historique EUMETSAT LFL, comptage station 15 km.
Un jour sans éclair n'est valide que si toute la fenêtre est couverte.
Les coordonnées sont des centres optiques, pas des impacts au sol.
"""
import argparse
import json
import os
import time
import signal
import hashlib
import multiprocessing as mp
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
import numpy as np
import requests
import eumdac
from collect import COLLECTION, PRODUCT_TIME, download_one, decode_product, Parallax, LUT, METHOD

class ProductDeadline(BaseException):
    pass

def bounded_product(product,name):
    def expired(signum,frame):
        raise ProductDeadline()
    old=signal.signal(signal.SIGALRM,expired)
    signal.setitimer(signal.ITIMER_REAL,35)
    try:
        return decode_product(download_one(product),name)
    finally:
        signal.setitimer(signal.ITIMER_REAL,0)
        signal.signal(signal.SIGALRM,old)

# Isolated processes: SIGALRM works per worker, and NetCDF is never decoded
# concurrently in threads. Product handles are inherited, not pickled.
_ARCHIVE_TASKS = []
def archive_worker(index):
    product,name,begin,finish=_ARCHIVE_TASKS[index]
    try:
        return index,bounded_product(product,name),None
    except (ProductDeadline,Exception) as exc:
        # Only report our own decoder diagnostics; do not write remote URLs or credentials.
        message=str(exc)
        detail=message if isinstance(exc,ValueError) and message.startswith(("Produit LFL :", "Produit LFL trop", "Données EUMETSAT :", "Corps NetCDF trop")) else ""
        return index,None,type(exc).__name__+(": "+detail[:200] if detail else "")

def archive_results(tasks,workers,deadline):
    global _ARCHIVE_TASKS
    _ARCHIVE_TASKS=tasks
    if workers==1 or len(tasks)<2:
        for i in range(len(tasks)):
            if time.monotonic()>=deadline:break
            yield archive_worker(i)
        return
    # Linux GitHub runner. One shared pool of up to six downloads, also for retries.
    ctx=mp.get_context("fork")
    pool=ctx.Pool(processes=min(workers,len(tasks)))
    try:
        results=pool.imap_unordered(archive_worker,range(len(tasks)),chunksize=1)
        for _ in tasks:
            remaining=deadline-time.monotonic()
            if remaining<=0:break
            try:
                result=results.next(timeout=remaining)
            except mp.TimeoutError:
                break
            yield result
    finally:
        pool.terminate()
        pool.join()
        _ARCHIVE_TASKS=[]

def archive_with_retry(tasks, workers, deadline):
    """Retry failed products at decreasing concurrency. Never replay a success."""
    pending = {}
    for index, points, error in archive_results(tasks, workers, deadline):
        if error is None:
            yield index, points, None
        else:
            pending[index] = error
    for attempt, delay, cap in [(2, 2, 2), (3, 5, 1)]:
        if not pending or time.monotonic() + 36 + delay >= deadline:
            break
        if attempt == 3 and len(pending) > 10:
            break
        print("REPRISE PRODUITS", attempt, len(pending), flush=True)
        time.sleep(delay)
        indices = list(pending)
        batch = [tasks[i] for i in indices]
        for offset, points, error in archive_results(batch, min(workers, cap), deadline):
            index = indices[offset]
            if error is None:
                del pending[index]
                yield index, points, None
            else:
                pending[index] = error
    for index, error in pending.items():
        yield index, None, error


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--date",required=True)
    p.add_argument("--pilot",action="store_true")
    p.add_argument("--workers",type=int,choices=(1,2,3,4,5,6),default=1)
    p.add_argument("--budget-seconds",type=int,default=540)
    a=p.parse_args()
    if not 60<=a.budget_seconds<=900:p.error("--budget-seconds must be 60..900")
    day=datetime.strptime(a.date,"%Y-%m-%d").replace(tzinfo=ZoneInfo("Europe/Paris"))
    start=day.astimezone(timezone.utc)
    if a.pilot: start+=timedelta(hours=16)
    end=start+timedelta(hours=1) if a.pilot else (day+timedelta(days=1)).astimezone(timezone.utc)
    if start<datetime(2024,7,4,tzinfo=timezone.utc) or end>datetime.now(timezone.utc)-timedelta(hours=2):
        raise ValueError("Période non disponible ou trop récente")
    token=eumdac.AccessToken((os.environ["EUMETSAT_CONSUMER_KEY"],os.environ["EUMETSAT_CONSUMER_SECRET"]))
    collection=eumdac.DataStore(token).get_collection(COLLECTION)
    products=list(collection.search(dtstart=(start-timedelta(minutes=15)).replace(tzinfo=None),dtend=(end+timedelta(minutes=15)).replace(tzinfo=None)))
    if not products or len(products)>170: raise RuntimeError("Nombre de produits inattendu")
    geo=requests.get("https://meteofrance.s3.sbg.io.cloud.ovh.net/data/synchro_ftp/REF_STATION/liste_fiches_clim.geojson",timeout=60)
    geo.raise_for_status()
    stations=[]
    for f in geo.json()["features"]:
        sid=str(f["properties"].get("num",""))
        lon,lat=map(float,f["geometry"]["coordinates"][:2])
        if len(sid)==8 and sid.isdigit() and 40.5<=lat<=52 and -7.5<=lon<=10:
            stations.append((sid,lat,lon))
    if len(stations)<100: raise RuntimeError("Catalogue station incomplet")
    # Exiger la même correction de parallaxe que la carte live.
    table=Parallax(LUT) if LUT.is_file() else None
    if table is None and not a.pilot: raise RuntimeError("LUT de parallaxe requise avant la publication quotidienne")
    def xyz(lat,lon):
        lat,lon=np.radians(lat),np.radians(lon)
        return np.stack([np.cos(lat)*np.cos(lon),np.cos(lat)*np.sin(lon),np.sin(lat)],axis=-1)
    from scipy.spatial import cKDTree
    tree=cKDTree(xyz([s[1] for s in stations],[s[2] for s in stations]))
    hits=np.zeros(len(stations),dtype=np.int64)
    intervals=[]; decoded=0; seen=set()
    checkpoint=Path(f"data/eumetsat-li/progress/{a.date}.json")
    station_signature=hashlib.sha256(json.dumps(stations,separators=(",",":")).encode()).hexdigest()
    signature={"schema":1,"date":a.date,"parallax":METHOD,"radius_km":15,
               "stations_sha256":station_signature,"start_utc":start.isoformat(),"end_utc":end.isoformat()}
    if not a.pilot and checkpoint.exists():
        try:
            c=json.loads(checkpoint.read_text())
            if any(c.get(k)!=v for k,v in signature.items()):raise ValueError("signature")
            saved=c["products"]
            allowed={str(p) for p in products}
            if len(saved)>170 or len(set(saved))!=len(saved) or any(name not in allowed or not PRODUCT_TIME.search(name) for name in saved):raise ValueError("catalogue")
            arr=np.asarray(c["hits"],dtype=np.int64)
            if arr.shape!=hits.shape or np.any(arr<0):raise ValueError("hits")
            intervals=[(max(start,datetime.strptime(PRODUCT_TIME.search(name).group(1),"%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)),min(end,datetime.strptime(PRODUCT_TIME.search(name).group(2),"%Y%m%d%H%M%S").replace(tzinfo=timezone.utc))) for name in saved]
            if any(y<=x for x,y in intervals):raise ValueError("intervalle")
            hits=arr;seen=set(saved);decoded=len(seen)
            print("REPRISE",a.date,decoded,"produits déjà validés",flush=True)
        except (ValueError,KeyError,TypeError,OverflowError):
            hits=np.zeros(len(stations),dtype=np.int64);seen=set();intervals=[];decoded=0
    def save_checkpoint():
        if a.pilot:return
        checkpoint.parent.mkdir(parents=True,exist_ok=True)
        tmp=checkpoint.with_suffix(".tmp")
        tmp.write_text(json.dumps({**signature,"products":sorted(seen),"hits":hits.tolist()},separators=(",",":")))
        tmp.replace(checkpoint)
    deadline=time.monotonic()+a.budget_seconds
    failed=0
    # Étendre le filtrage du décodeur de production pour tenir compte
    # du rayon et du décalage de parallaxe aux frontières du domaine.
    import collect
    collect.WEST,collect.SOUTH,collect.EAST,collect.NORTH=-8.0,40.0,10.5,52.5
    tasks=[]; catalogue_intervals=[]; catalog_names=set()
    for product in sorted(products,key=str):
        name=str(product)
        m=PRODUCT_TIME.search(name)
        if not m or name in catalog_names:continue
        begin,finish=[datetime.strptime(s,"%Y%m%d%H%M%S").replace(tzinfo=timezone.utc) for s in m.groups()]
        if finish<=start or begin>=end:continue
        catalog_names.add(name)
        catalogue_intervals.append((max(start,begin),min(end,finish)))
        if name not in seen:tasks.append((product,name,begin,finish))
    def coverage_stats(seq):
        cursor=start; covered=0.; gap=0.
        for x,y in sorted(seq):
            if x>cursor:gap=max(gap,(x-cursor).total_seconds())
            if y>cursor:covered+=(y-max(x,cursor)).total_seconds();cursor=y
        return covered/(end-start).total_seconds(),max(gap,(end-cursor).total_seconds())
    catalog_coverage,catalog_gap=coverage_stats(catalogue_intervals)
    print("CATALOGUE",a.date,len(catalog_names),"produits","couverture",round(catalog_coverage,6),"lacune max secondes",catalog_gap,"restants",len(tasks),"workers",a.workers,flush=True)
    for index,pts,error in archive_with_retry(tasks,a.workers,deadline):
        product,name,begin,finish=tasks[index]
        if error is not None:
            failed+=1
            print("PRODUIT DIFFERE",begin.isoformat(),error,flush=True)
            continue
        seen.add(name); intervals.append((max(start,begin),min(end,finish))); decoded+=1
        lat=[];lon=[]
        for v in pts:
            if start.timestamp()<=v["ts"]<end.timestamp():
                y,x=table.correct(v["lat"],v["lon"],v["ts"]) if table else (v["lat"],v["lon"])
                lat.append(y);lon.append(x)
        if lat:
            for indexes in tree.query_ball_point(xyz(lat,lon),2*np.sin(15/(2*6371.0088))):
                hits[indexes]+=1
        save_checkpoint()
        print("Produit décodé",decoded,"points France élargie",len(lat),flush=True)
    cursor=start; coverage=0.; largest_gap=0.
    for x,y in sorted(intervals):
        if x>cursor: largest_gap=max(largest_gap,(x-cursor).total_seconds())
        if y>cursor: coverage+=(y-max(x,cursor)).total_seconds();cursor=y
    largest_gap=max(largest_gap,(end-cursor).total_seconds())
    seconds=(end-start).total_seconds()
    # Les petites discontinuités de chronométrage sont tolérées, pas un cycle manquant.
    complete=coverage/seconds>=.995 and largest_gap<=30
    print("DIAGNOSTIC",a.date,"catalogue",len(catalog_names),"decodes",decoded,"echecs",failed,"non_traites",max(0,len(tasks)-(decoded-(len(catalog_names)-len(tasks)))-failed),flush=True)
    data={"schema":1,"source":"EUMETSAT MTG LI LFL EO:EUM:DAT:0691","date":a.date,
          "pilot":a.pilot,"start_utc":start.isoformat(),"end_utc":end.isoformat(),
          "radius_km":15,"parallax":METHOD if table else "uncorrected_pilot_only","products":decoded,"coverage_fraction":round(coverage/seconds,6),
          "max_gap_seconds":largest_gap,"complete":complete,"station_count":len(stations),
          "catalogue_products":len(catalog_names),"catalogue_coverage_fraction":round(catalog_coverage,6),"catalogue_max_gap_seconds":catalog_gap,"failed_products_this_run":failed,
          "stations_with_flashes":{s[0]:int(h) for s,h in zip(stations,hits) if h>0},
          "station_ids":[s[0] for s in stations]}
    out=Path("data/eumetsat-li/pilot.json" if a.pilot else f"data/eumetsat-li/daily/{a.date}.json")
    out.parent.mkdir(parents=True,exist_ok=True)
    tmp=out.with_suffix(".tmp");tmp.write_text(json.dumps(data,separators=(",",":"))+"\n");tmp.replace(out)
    if complete and not a.pilot:checkpoint.unlink(missing_ok=True)
    print("Bilan",json.dumps({k:v for k,v in data.items() if k not in ("station_ids","stations_with_flashes")}),flush=True)
    if not complete: raise RuntimeError("Couverture insuffisante ; aucune publication")
if __name__=="__main__":
    try: main()
    except Exception as exc:
        # Ne jamais consigner d'URL signée ni de jeton.
        print("Echec archive:",type(exc).__name__,flush=True)
        raise SystemExit(1)
