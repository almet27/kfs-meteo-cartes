#!/usr/bin/env python3
"""Small bounded qualification of regional original AROME HD runs via Open-Meteo."""
import requests,json,math
from datetime import datetime,timezone
BASE="https://single-runs-api.open-meteo.com/v1/forecast"
# Nine sample locations, not a native 1.3 km grid.
points=[(lat,lon) for lat in [48.25,48.75,49.25] for lon in [-.25,.625,1.5]]
def main():
    q={"latitude":",".join(str(p[0]) for p in points),"longitude":",".join(str(p[1]) for p in points),"models":"meteofrance_arome_france_hd","run":"2026-08-14T18:00","hourly":"precipitation,cape,wind_gusts_10m,temperature_2m","timezone":"GMT","cell_selection":"nearest","timeformat":"iso8601"}
    r=requests.get(BASE,params=q,timeout=60)
    print("Regional multi-location HTTP",r.status_code,flush=True)
    r.raise_for_status()
    d=r.json();assert isinstance(d,list) and len(d)==len(points)
    for (lat,lon),p in zip(points,d):
        assert abs(p["latitude"]-lat)<.03 and abs(p["longitude"]-lon)<.03
        assert p["hourly_units"]["cape"]=="J/kg" and p["hourly_units"]["precipitation"]=="mm"
        h=p["hourly"];i=h["time"].index("2026-08-15T00:00")
        print(json.dumps({"requested":[lat,lon],"returned":[p["latitude"],p["longitude"]],"valid_utc":h["time"][i],"cape":h["cape"][i],"precipitation":h["precipitation"][i],"gust":h["wind_gusts_10m"][i]},allow_nan=False),flush=True)
    print("Validated regional points",len(d),flush=True)
if __name__=="__main__":main()
