#!/usr/bin/env python3
"""Read-only, one-lead KFS V2 native ensemble pilot. No production publication.

Fetch only Z500 messages, verify each member/cycle/lead/level and sample
the common 2.5 degree grid without spatial or temporal interpolation.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import tempfile
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import numpy as np
from eccodes import codes_get, codes_get_array, codes_grib_new_from_file, codes_release
from kfs_v2_ensemble_scenarios import GRID_LAT, GRID_LON, EXPECTED, LEADS, scenarios

ECMWF_ROOTS=("https://data.ecmwf.int/forecasts",
             "https://ecmwf-forecasts.s3.eu-central-1.amazonaws.com")
NOAA="https://nomads.ncep.noaa.gov/cgi-bin/filter_gefs_atmos_0p50a.pl"
MAX_MESSAGE=16_000_000

def get(url, offset=None, length=None):
    headers={"User-Agent":"KFS-METEO/2.0 experimental Z500 pilot"}
    if offset is not None:
        if not 0 < length <= MAX_MESSAGE or offset < 0:
            raise ValueError("Invalid byte range")
        headers["Range"]=f"bytes={offset}-{offset+length-1}"
    with urlopen(Request(url,headers=headers),timeout=40) as response:
        if offset is not None and (response.status!=206 or not response.headers.get("Content-Range","").startswith(f"bytes {offset}-{offset+length-1}/")):
            raise ValueError("Unexpected HTTP range response")
        raw=response.read((length if offset is not None else MAX_MESSAGE)+1)
    if len(raw)>MAX_MESSAGE or (length is not None and len(raw)!=length):
        raise ValueError("Unexpected response size")
    return raw

def ecmwf_index(run,lead):
    suffix=f"{run:%Y%m%d}/{run:%H}z/ifs/0p25/enfo/{run:%Y%m%d%H}0000-{lead}h-enfo-ef"
    errors=[]
    for root in ECMWF_ROOTS:
        try:
            url=root+"/"+suffix
            records={}
            for line in get(url+".index").splitlines():
                row=json.loads(line)
                if str(row.get("param")) not in ("gh","z","156","129") or str(row.get("levelist"))!="500":
                    continue
                number=int(row["number"])
                if number in records:
                    raise ValueError("Duplicate ECMWF member in index")
                records[number]=(int(row["_offset"]),int(row["_length"]))
            if set(records)!=set(range(1,51)):
                raise ValueError("ECMWF index missing Z500 perturbed members")
            return url+".grib2",records
        except Exception as exc:
            errors.append(f"{root}: {exc}")
    raise RuntimeError("; ".join(errors))

def sample(lat,lon,values):
    lon=(lon+180)%360-180
    r=np.rint((lat-GRID_LAT[0])/2.5).astype(int)
    c=np.rint((lon-GRID_LON[0])/2.5).astype(int)
    good=(r>=0)&(r<len(GRID_LAT))&(c>=0)&(c<len(GRID_LON))&(
        abs(lat-(GRID_LAT[0]+2.5*r))<1e-5)&(abs(lon-(GRID_LON[0]+2.5*c))<1e-5)
    keys=r[good]*len(GRID_LON)+c[good]
    n=len(GRID_LAT)*len(GRID_LON)
    if len(keys)!=n or not np.array_equal(np.sort(keys),np.arange(n)):
        raise ValueError("Incomplete or duplicate common-grid points")
    return values[good][np.argsort(keys)].tolist()

def decode(raw,run,lead,member):
    if not raw.startswith(b"GRIB") or not raw.endswith(b"7777"):
        raise ValueError("Expected complete GRIB message")
    valid=run+timedelta(hours=lead)
    with tempfile.TemporaryFile() as f:
        f.write(raw)
        f.seek(0)
        h=codes_grib_new_from_file(f)
        if h is None:
            raise ValueError("No GRIB")
        try:
            expected={"dataDate":int(run.strftime("%Y%m%d")),"dataTime":run.hour*100,
                      "endStep":lead,"validityDate":int(valid.strftime("%Y%m%d")),
                      "validityTime":valid.hour*100,"level":500}
            if any(int(codes_get(h,k))!=v for k,v in expected.items()):
                raise ValueError("Wrong native cycle, lead, valid time or level")
            if str(codes_get(h,"typeOfLevel"))!="isobaricInhPa":
                raise ValueError("Expected pressure level")
            if int(codes_get(h,"perturbationNumber"))!=member:
                raise ValueError("Wrong member")
            short=str(codes_get(h,"shortName")).lower()
            units=str(codes_get(h,"units")).lower().replace(" ","")
            values=np.asarray(codes_get_array(h,"values"),dtype=float)
            if short=="z" and units in ("m**2s**-2","m2s-2","m^2s^-2","m2/s2"):
                values/=9.80665
            elif short!="gh" or units not in ("gpm","m"):
                raise ValueError("Unexpected Z500 parameter or units: "+short+" "+units)
            if int(codes_get(h,"numberOfMissing")):
                raise ValueError("Missing native values")
            row=sample(np.asarray(codes_get_array(h,"latitudes")),
                       np.asarray(codes_get_array(h,"longitudes")),values)
        finally:
            codes_release(h)
        extra=codes_grib_new_from_file(f)
        if extra is not None:
            codes_release(extra)
            raise ValueError("Unexpected multiple messages")
    return row

def noaa_member(run,lead,member):
    params={"file":f"gep{member:02d}.t{run:%H}z.pgrb2a.0p50.f{lead:03d}",
            "var_HGT":"on","lev_500_mb":"on","subregion":"",
            "leftlon":-65,"rightlon":40,"toplat":80,"bottomlat":30,
            "dir":f"/gefs.{run:%Y%m%d}/{run:%H}/atmos/pgrb2ap5"}
    return decode(get(NOAA+"?"+urlencode(params)),run,lead,member)

def acquire(run,lead):
    url,index=ecmwf_index(run,lead)
    valid=(run+timedelta(hours=lead)).isoformat()
    result={"run_utc":run.isoformat(),"valid_utc":valid,"lead_hours":lead,
            "lat":GRID_LAT,"lon":GRID_LON,"units":"gpm","sources":{}}
    def ens(member):
        return decode(get(url,*index[member]),run,lead,member)
    for source,fn in (("ifs_ens",ens),("gefs",lambda m:noaa_member(run,lead,m))):
        count=EXPECTED[source]
        with ThreadPoolExecutor(max_workers=2) as pool:
            fields={}
            for member,field in enumerate(pool.map(fn,range(1,count+1)),1):
                fields[str(member)]=field
                print(source,member,"/",count,flush=True)
        result["sources"][source]={"run_utc":run.isoformat(),"valid_utc":valid,"members":fields}
    return result

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--run",required=True,help="YYYYMMDDHH UTC, exact main cycle")
    parser.add_argument("--lead",type=int,choices=LEADS,default=240)
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    run=datetime.strptime(args.run,"%Y%m%d%H").replace(tzinfo=timezone.utc)
    if run.hour not in (0,12) or run>datetime.now(timezone.utc):
        parser.error("Main cycle in the past required")
    data=acquire(run,args.lead)
    # Sensitivity: threshold is not scientifically calibrated.
    summary={str(t):scenarios(data,t) for t in (90,120,150)}
    args.output.mkdir(parents=True,exist_ok=True)
    (args.output/"members.json").write_text(json.dumps(data,allow_nan=False))
    (args.output/"scenarios.json").write_text(json.dumps(summary,indent=2,allow_nan=False))
    print("Native members validated:",EXPECTED,"scenario counts:",
          {t:s["scenario_count"] for t,s in summary.items()},flush=True)

if __name__=="__main__":
    main()
