"""KFS 2026: true optical flash counts on a fixed grid, separate from stations."""
import json
import math
import os
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from collections import defaultdict

from catalogue_2026 import bounds, gaps
from collect import COLLECTION, PRODUCT_TIME, METHOD, LUT, Parallax
from archive_station import archive_with_retry
import collect

ROOT = Path("data/eumetsat-li")
GRID = ROOT / "grid-2026"
WEST, SOUTH, STEP, NX, NY = -7.5, 40.5, .25, 70, 46
SIZE = NX * NY
META = {"schema": 1, "source": "EUMETSAT MTG LI LFL", "year": 2026,
        "timezone": "Europe/Paris", "parallax": METHOD,
        "west": WEST, "south": SOUTH, "step": STEP, "nx": NX, "ny": NY}

def read(p):
    try:
        return json.loads(p.read_text())
    except FileNotFoundError:
        return {}

def write(p, data):
    p.parent.mkdir(parents=True, exist_ok=True)
    t = p.with_suffix(".tmp")
    t.write_text(json.dumps(data, separators=(",", ":"), allow_nan=False) + "\n")
    t.replace(p)

def index(lon, lat):
    if not (math.isfinite(lon) and math.isfinite(lat)
            and WEST <= lon < WEST + NX*STEP and SOUTH <= lat < SOUTH + NY*STEP):
        return None
    return int((lat-SOUTH)/STEP)*NX + int((lon-WEST)/STEP)

def valid_counts(counts):
    return (isinstance(counts, list) and len(counts) == SIZE
            and all(type(v) is int and v >= 0 for v in counts))

def plan():
    # Reprocess only dates already judged map-eligible by the station archive.
    # Rotate unfinished dates; recent observations have priority initially.
    src = read(ROOT / "yearly/2026-map.json")
    days = src.get("periods", {}).get("annee", {}).get("dates", [])
    now = datetime.now(timezone.utc)
    ready = []
    for key in sorted(set(days)):
        day = date.fromisoformat(key)
        if day.year != 2026 or bounds(day)[1] > now-timedelta(hours=2):
            continue
        if (GRID / "daily" / (key+".json")).exists():
            continue
        cp = read(GRID / "progress" / (key+".json"))
        ready.append((cp.get("attempt", 0), -day.toordinal(), key))
    return [v[2] for v in sorted(ready)]

def collect_day(key):
    day = date.fromisoformat(key)
    start, stop = bounds(day)
    if day.year != 2026 or stop > datetime.now(timezone.utc)-timedelta(hours=2):
        raise ValueError("Invalid date")
    out = GRID / "daily" / (key+".json")
    if out.exists():
        return
    cp = GRID / "progress" / (key+".json")
    old = read(cp)
    counts, seen = old.get("counts", [0]*SIZE), old.get("products", [])
    if old and (any(old.get(k)!=v for k,v in META.items())
                or old.get("date") != key or not valid_counts(counts)
                or not isinstance(seen,list) or len(seen)!=len(set(seen))):
        raise ValueError("Invalid grid checkpoint")
    seen=set(seen)
    attempt = int(time.time())
    def save():
        write(cp, {**META,"date":key,"attempt":attempt,"counts":counts,"products":sorted(seen)})
    save()
    import eumdac
    table = Parallax(LUT)
    collect.WEST,collect.SOUTH,collect.EAST,collect.NORTH=-8.5,39.5,11,53
    token=eumdac.AccessToken((os.environ["EUMETSAT_CONSUMER_KEY"],os.environ["EUMETSAT_CONSUMER_SECRET"]))
    collection=eumdac.DataStore(token).get_collection(COLLECTION)
    products=list(collection.search(dtstart=(start-timedelta(minutes=15)).replace(tzinfo=None),
                                   dtend=(stop+timedelta(minutes=15)).replace(tzinfo=None)))
    if not products or len(products)>170:
        raise RuntimeError("Unexpected catalogue size")
    items={}
    for product in products:
        name=str(product); m=PRODUCT_TIME.search(name)
        if not m: raise ValueError("Unexpected product name")
        a,b=[datetime.strptime(t,"%Y%m%d%H%M%S").replace(tzinfo=timezone.utc) for t in m.groups()]
        if a<stop and b>start and b>a:
            items[name]=(product,name,a,b)
    if not seen<=items.keys():
        raise ValueError("Catalogue changed; retain existing checkpoint for review")
    tasks=[items[n] for n in sorted(items) if n not in seen]
    for i,points,error in archive_with_retry(tasks,2,time.monotonic()+900):
        if error is not None: continue
        name=tasks[i][1]
        delta=defaultdict(int)
        for p in points:
            if start.timestamp()<=p["ts"]<stop.timestamp():
                lat,lon=table.correct(p["lat"],p["lon"],p["ts"])
                idx=index(lon,lat)
                if idx is not None: delta[idx]+=1
        for idx,n in delta.items(): counts[idx]+=n
        seen.add(name)
        save()
    # Only complete or explicitly high-coverage partial days are published.
    spans=[(items[n][2],items[n][3]) for n in seen]
    hole=gaps(day,spans)
    cursor=start; seconds=0.; largest=0.
    for a,b in sorted(spans):
        a,b=max(a,start),min(b,stop)
        if a>cursor: largest=max(largest,(a-cursor).total_seconds())
        if b>cursor: seconds+=(b-max(a,cursor)).total_seconds(); cursor=b
    largest=max(largest,(stop-cursor).total_seconds())
    fraction=seconds/(stop-start).total_seconds()
    if hole and not hole["map_eligible"]:
        print("DEFERRED",key,len(seen),len(items),flush=True)
        return
    write(out,{**META,"date":key,"complete":hole is None,
               "coverage_fraction":round(fraction,6),
               "max_gap_seconds":largest,
               "counts":counts})
    cp.unlink(missing_ok=True)
    print("PUBLISHED",key,sum(counts),"optical flashes",flush=True)

def aggregate():
    groups=defaultdict(list)
    for p in sorted((GRID/"daily").glob("2026-??-??.json")):
        d=read(p)
        if (any(d.get(k)!=v for k,v in META.items()) or d.get("date")!=p.stem
                or not valid_counts(d.get("counts")) or type(d.get("complete")) is not bool
                or not .99<=d.get("coverage_fraction",0)<=1
                or not 0<=d.get("max_gap_seconds",9999)<=900):
            raise ValueError("Invalid grid day "+str(p))
        groups[p.stem[5:7]].append(d)
        groups["annee"].append(d)
    periods={}
    for tag,days in groups.items():
        periods[tag]={"dates":[d["date"] for d in days],
                      "partial_dates":{d["date"]:{"coverage_fraction":d["coverage_fraction"],
                           "max_gap_seconds":d["max_gap_seconds"]} for d in days if not d["complete"]},
                      "counts":[sum(d["counts"][i] for d in days) for i in range(SIZE)],
                      "active_days":[sum(d["counts"][i]>0 for d in days) for i in range(SIZE)]}
    if periods:
        write(ROOT/"yearly/2026-grid.json",{**META,"periods":periods})

def selftest():
    assert index(WEST,SOUTH)==0
    assert index(WEST+STEP,SOUTH)==1
    assert index(WEST,SOUTH+STEP)==NX
    assert index(WEST+NX*STEP,SOUTH) is None
    assert index(WEST,SOUTH+NY*STEP) is None
    assert index(float("nan"),SOUTH) is None
    assert valid_counts([0]*SIZE) and not valid_counts([-1]*SIZE)
    print("Grid checks passed")

if __name__=="__main__":
    action=sys.argv[1]
    if action=="test": selftest()
    elif action=="plan": print("\n".join(plan()[:3]))
    elif action=="collect": collect_day(sys.argv[2])
    elif action=="aggregate": aggregate()
    else: raise ValueError("Unknown action")
