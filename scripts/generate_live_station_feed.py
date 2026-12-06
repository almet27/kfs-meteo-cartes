#!/usr/bin/env python3
"""Compact observed temperature/weather feed, independent of the 147 map renders."""
import argparse
import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path
import generate_station_maps as m

def stamp(p):
    try:
        t=datetime.fromisoformat(str(p.get("validity_time")).replace("Z","+00:00"))
        return t.astimezone(timezone.utc) if t.tzinfo else None
    except (ValueError,TypeError):
        return None

def bounded(p,key,lo,hi):
    v=m.as_number(p.get(key))
    return v if v is not None and lo<=v<=hi else None

def build(current,hourly,names,elevations,now):
    rows=[]; weather=[]; nowcast=[]; times=[]
    for sid,(lon,lat,p) in current.items():
        t=stamp(p)
        if not t or not timedelta(0)<=now-t<=timedelta(minutes=90) or not (-5.8<=lon<=10 and 41.1<=lat<=51.6):
            continue
        ts=t.isoformat().replace("+00:00","Z")
        temp=m.kelvin(p.get("t"))
        label=next((str(p[k]).strip()[:40] for k in ("geo_nom","geo_nom_station","nom_usuel","nom_station","nom","name") if isinstance(p.get(k),str) and p[k].strip()),"")
        label=names.get(str(sid).zfill(8),label)
        if temp is not None and -55<=temp<=55:
            rows.append([round(lon,4),round(lat,4),temp,label[:40]])
            times.append(t)
        h=hourly.get(sid,(None,None,{}))[2]
        ht=stamp(h)
        rain=bounded(p,"rr_per",0,100); vis=bounded(p,"vv",0,100000); sun=bounded(p,"insolh",0,6)
        cloud=bounded(h,"n",0,8) if ht and timedelta(0)<=now-ht<=timedelta(hours=2) else None
        if any(v is not None for v in (rain,vis,sun,cloud)):
            weather.append([round(lon,5),round(lat,5),ts,rain,vis,sun,cloud,ht.isoformat().replace("+00:00","Z") if cloud is not None else None,sid])
        dew=m.kelvin(p.get("td")); rh=bounded(p,"u",0,100); wind=m.kmh(p.get("ff"))
        if temp is not None and dew is not None and dew>temp+.5: dew=None
        if rh is None and temp is not None and dew is not None:
            rh=round(min(100,max(0,100*math.exp(17.625*dew/(243.04+dew)-17.625*temp/(243.04+temp)))),1)
        if any(v is not None for v in (temp,dew,rh,wind)):
            nowcast.append([round(lon,5),round(lat,5),ts,elevations.get(str(sid).zfill(8)),temp,dew,rh,wind])
    if len(rows)<100: raise RuntimeError(f"Insufficient fresh temperature observations: {len(rows)}")
    return {"schema":1,"observation_utc":max(times).isoformat().replace("+00:00","Z"),"generated_utc":now.isoformat().replace("+00:00","Z"),"rows":rows,"web_weather_schema":1,"web_weather":weather,"web_nowcast_schema":1,"web_nowcast":nowcast}

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--self-test",action="store_true")
    args=parser.parse_args()
    now=datetime.now(timezone.utc)
    if args.self_test:
        p={"t":280.15,"rr_per":0,"validity_time":now.isoformat()}
        current={str(i):(2,48,p) for i in range(100)}
        current["old"]=(2,48,dict(p,validity_time=(now-timedelta(hours=3)).isoformat()))
        d=build(current,{}, {}, {},now)
        assert len(d["rows"])==100 and len(d["web_weather"])==100 and d["rows"][0][2]==7 and d["web_weather"][0][3]==0
        print("Compact live observations tests passed")
        return
    auth=m.token()
    current=m.stations(m.obs(auth))
    now=datetime.now(timezone.utc)
    end=(now-timedelta(minutes=18)).replace(minute=0,second=0,microsecond=0)
    try: hourly=m.stations(m.obs(auth,period="horaire",date=end.strftime("%Y-%m-%dT%H:%M:%SZ")))
    except RuntimeError as exc:
        print("Hourly clouds unavailable:",exc,flush=True)
        hourly={}
    elevations={}
    names=m.station_names(elevations)
    doc=build(current,hourly,names,elevations,datetime.now(timezone.utc))
    out=Path("station-live");out.mkdir(exist_ok=True)
    (out/"live-temperatures.json").write_text(json.dumps(doc,ensure_ascii=False,separators=(",",":")),encoding="utf-8")
    print("LIVE_STATIONS",doc["observation_utc"],len(doc["rows"]),len(doc["web_weather"]),flush=True)
if __name__=="__main__":main()
