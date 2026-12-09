#!/usr/bin/env python3
"""Check real 0-72h model output availability without downloading GRIB data.

This is a low-cost watcher, not a claim of zero-latency publication.
ECMWF may publish successive steps at different moments; the 72h probe only
becomes 'complete_72h' when its native file is advertised by the source.
NOAA is checked against original GRIB index files via HTTPS HEAD.
"""
from __future__ import annotations
from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import os
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

OUT=Path("forecast-maps/france/latest-cycles.json")
SPECS={
    "ifs":{"hour":3,"source":"ECMWF IFS Open Data"},
    "aifs-single":{"hour":6,"source":"ECMWF AIFS Open Data"},
    "gfs":{"hour":3,"source":"NOAA NCEP GFS"},
    "aigfs":{"hour":6,"source":"NOAA NCEP AIGFS"},
}


def iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def stamp(value):
    if isinstance(value,datetime):
        return iso(value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value)
    dt=datetime.fromisoformat(str(value).replace("Z","+00:00"))
    return iso(dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt)


def ecmwf_latest(model, step):
    from ecmwf.opendata import Client
    client=Client(source="ecmwf",model=model,resol="0p25")
    return stamp(client.latest(stream="oper",type="fc",step=step,param="2t"))


def noaa_index(model, cycle, step):
    date=cycle.strftime("%Y%m%d")
    hh=cycle.strftime("%H")
    if model=="gfs":
        path=f"gfs.{date}/{hh}/atmos/gfs.t{hh}z.pgrb2.0p25.f{step:03}.idx"
        urls=(
            "https://nomads.ncep.noaa.gov/pub/data/nccf/com/gfs/prod/"+path,
            "https://noaa-gfs-bdp-pds.s3.amazonaws.com/"+path,
        )
    else:
        path=f"aigfs.{date}/{hh}/model/atmos/grib2/aigfs.t{hh}z.sfc.f{step:03}.grib2.idx"
        urls=("https://nomads.ncep.noaa.gov/pub/data/nccf/com/aigfs/prod/"+path,)
    for url in urls:
        try:
            req=Request(url,method="HEAD",headers={"User-Agent":"KFS-Meteo/1.0"})
            with urlopen(req,timeout=12) as response:
                if response.status==200:
                    length=response.headers.get("Content-Length")
                    if length is None or int(length)>0:
                        return True
        except (HTTPError,URLError,TimeoutError,ValueError,OSError):
            continue
    return False


def noaa_latest(model, step):
    now=datetime.now(timezone.utc)
    cycle=now.replace(minute=0,second=0,microsecond=0)
    cycle=cycle.replace(hour=(cycle.hour//6)*6)
    for n in range(8):
        choice=cycle-timedelta(hours=6*n)
        if noaa_index(model,choice,step):
            return iso(choice)
    return None


def main():
    old={}
    if OUT.is_file():
        try: old=json.loads(OUT.read_text(encoding="utf-8"))
        except (ValueError,OSError): pass
    models={}
    warnings={}
    for model,info in SPECS.items():
        interval=info["hour"]
        try:
            if model in ("ifs","aifs-single"):
                initial=ecmwf_latest(model,interval)
                early=ecmwf_latest(model,12)
                complete=ecmwf_latest(model,72)
            else:
                initial=noaa_latest(model,interval)
                early=noaa_latest(model,12)
                complete=noaa_latest(model,72)
            if initial is None:
                warnings[model]="Le nouveau run n'a pas ete confirme par la source NOAA"
            # Horodatage de la PREMIERE observation réelle du cycle.
            # Ne jamais horodater rétroactivement un run déjà connu :
            # cela déclencherait des annonces Discord tardives au redémarrage.
            previous=old.get("models",{}).get(model,{})
            previous_run=previous.get("latest_first_step_utc")
            if initial and previous_run and initial>previous_run:
                # Un cycle strictement PLUS RÉCENT : événement de démarrage.
                first_detected=iso(datetime.now(timezone.utc))
            elif initial and initial==previous_run:
                first_detected=previous.get("first_detected_utc")
            else:
                # Redémarrage, perte de source ou retour en arrière : pas d'alerte.
                first_detected=None
            models[model]={
                "source":info["source"],"native_step_h":interval,
                "latest_first_step_utc":initial,
                "first_detected_utc":first_detected,
                "latest_12h_temperature_step_utc":early,
                "early_12h_available_for_latest_run":bool(initial and early and initial==early),
                "latest_72h_temperature_step_utc":complete,
                "temperature_72h_available_for_latest_run":bool(initial and complete and initial==complete),
                "all_required_fields_verified":False,  # must be checked by GRIB atlas generation
            }
        except Exception as exc:
            previous=old.get("models",{}).get(model,{})
            models[model]={**previous,"source":info["source"],
                           "native_step_h":interval,"check_error":str(exc)[:200]}
            warnings[model]="Echec de la verification : pas de nouveau run annonce"
    # Dispatch only genuinely new 72h source cycles, not unchanged polls.
    ready_models=[model for model,record in models.items()
                  if record.get("temperature_72h_available_for_latest_run")
                  and record.get("latest_72h_temperature_step_utc")
                  and record.get("latest_72h_temperature_step_utc") != old.get("models",{}).get(model,{}).get("latest_72h_temperature_step_utc")]
    early_models=[model for model,record in models.items()
                  if record.get("early_12h_available_for_latest_run")
                  and record.get("latest_12h_temperature_step_utc")
                  and record.get("latest_12h_temperature_step_utc") != old.get("models",{}).get(model,{}).get("latest_12h_temperature_step_utc")
                  and model not in ready_models]
    output_path=os.environ.get("GITHUB_OUTPUT")
    if output_path:
        with open(output_path,"a",encoding="utf-8") as output_file:
            output_file.write("ready_models="+",".join(ready_models)+"\n")
            output_file.write("early_models="+",".join(early_models)+"\n")
    same=(models==old.get("models"))
    if same:
        print("No new verified source cycle; no repository commit")
        return
    output={"schema":1,"generated_utc":iso(datetime.now(timezone.utc)),
            "models":models,"warnings":warnings,
            "note":"Latest source availability, not a completed/posted forecast map. GitHub scheduled checks may be delayed."}
    OUT.parent.mkdir(parents=True,exist_ok=True)
    OUT.write_text(json.dumps(output,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(output,ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
