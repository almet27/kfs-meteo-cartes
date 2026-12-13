#!/usr/bin/env python3
"""Bounded local detail sample of original AROME HD runs for experimental replay."""
import requests,json,math,time
from pathlib import Path
from datetime import datetime,timezone,timedelta
BASE="https://single-runs-api.open-meteo.com/v1/forecast"
START=datetime(2026,8,14,16,tzinfo=timezone.utc)
END=START+timedelta(hours=14)
RUNS=[datetime(2026,8,14,h,tzinfo=timezone.utc) for h in (12,15,18,21)]+[datetime(2026,8,15,0,tzinfo=timezone.utc)]
POINTS=[(round(48.5+i*.05,2),round(.35+j*.05,2)) for i in range(11) for j in range(13)]
FIELDS={"precipitation":"mm","cape":"J/kg","wind_gusts_10m":"km/h","temperature_2m":"°C"}
RANGES={"precipitation":(0,200),"cape":(0,15000),"wind_gusts_10m":(0,400),"temperature_2m":(-80,65)}
def main():
    out=Path("laigle-arome-local");out.mkdir(exist_ok=True)
    session=requests.Session();manifest=[]
    for run in RUNS:
        points=[];seen=set();times=None
        for offset in range(0,len(POINTS),25):
            batch=POINTS[offset:offset+25]
            q={"latitude":",".join(str(p[0]) for p in batch),"longitude":",".join(str(p[1]) for p in batch),"models":"meteofrance_arome_france_hd","run":run.strftime("%Y-%m-%dT%H:%M"),"hourly":",".join(FIELDS),"timezone":"GMT","cell_selection":"nearest","timeformat":"iso8601"}
            r=session.get(BASE,params=q,timeout=(15,90))
            print("Run",run.isoformat(),"batch",offset,"HTTP",r.status_code,flush=True)
            r.raise_for_status()
            d=r.json();assert isinstance(d,list) and len(d)==len(batch)
            for (lat,lon),p in zip(batch,d):
                y,x=float(p["latitude"]),float(p["longitude"])
                assert abs(y-lat)<.015 and abs(x-lon)<.015 and (y,x) not in seen
                seen.add((y,x))
                assert all(p["hourly_units"][k]==u for k,u in FIELDS.items())
                h=p["hourly"];all_times=h["time"]
                assert all(len(h[k])==len(all_times) for k in FIELDS)
                indices=[i for i,t in enumerate(all_times) if max(START,run)<=datetime.fromisoformat(t).replace(tzinfo=timezone.utc)<=END]
                selected=[datetime.fromisoformat(all_times[i]).replace(tzinfo=timezone.utc).isoformat() for i in indices]
                assert selected and len(selected)==len(set(selected))
                if times is None:times=selected
                assert selected==times
                fields={}
                for k in FIELDS:
                    lo,hi=RANGES[k];values=[h[k][i] for i in indices]
                    assert all(v is None or isinstance(v,(int,float)) and math.isfinite(v) and lo<=v<=hi for v in values)
                    fields[k]=values
                points.append({"lat":y,"lon":x,"fields":fields})
            time.sleep(5)
        assert len(points)==len(POINTS)==143
        file=run.strftime("arome-%Y%m%d%H.json")
        entry={"run_utc":run.isoformat(),"available_utc":(run+timedelta(hours=2)).isoformat(),"file":file,"points":len(points)}
        d={"schema":1,"case":"laigle-20260814-15","model":"meteofrance_arome_france_hd","source":"Météo-France / Open-Meteo Single Runs API","license":"CC BY 4.0","sample_step_deg":.05,"interpolated":False,"bounds_wsen":[.35,48.5,.95,49.],"units":FIELDS,"run_utc":entry["run_utc"],"available_utc":entry["available_utc"],"valid_utc":times,"points":points}
        (out/file).write_text(json.dumps(d,separators=(",",":"),allow_nan=False))
        manifest.append(entry)
        print("Validated local run",run.isoformat(),len(points),"points",len(times),"hours",flush=True)
    m={"schema":1,"case":"laigle-20260814-15","model":"meteofrance_arome_france_hd","source":"Météo-France / Open-Meteo Single Runs API","license":"CC BY 4.0","sample_step_deg":.05,"availability_basis":"simulated run initialization +2 h; actual historical delivery unknown","runs":manifest}
    (out/"manifest.json").write_text(json.dumps(m,separators=(",",":"),allow_nan=False))
    print("Validated archive",len(manifest),"runs",len(POINTS)*len(manifest),"sample locations",flush=True)
if __name__=="__main__":main()
