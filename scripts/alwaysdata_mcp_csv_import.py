"""Import CSV Infoclimat via MCP; fixed local archive, no arbitrary paths."""
import csv
import datetime as dt
import fcntl
import importlib.util
import io
import json
import re
import sqlite3
from pathlib import Path
from urllib.request import Request, urlopen

BASE = Path.home() / "kfs-infoclimat"
CAT = "https://www.infoclimat.fr/opendata/stations_xhr.php?format=geojson"
MAX_BYTES = 512000
MAX_ROWS = 10000

def parse_csv(csv_text, today):
    if not isinstance(csv_text, str) or len(csv_text.encode("utf-8")) > MAX_BYTES:
        raise ValueError("CSV trop volumineux (512 ko maximum)")
    lines = csv_text.lstrip("\ufeff").splitlines()
    meta = [line for line in lines if line.startswith("#")]
    if not any("Licence Ouverte" in line for line in meta) or not any("Source: www.infoclimat.fr" in line for line in meta):
        raise ValueError("Source ou licence ouverte absente")
    reader = csv.DictReader(io.StringIO("\n".join(line for line in lines if not line.startswith("#"))), delimiter=";")
    required = {"station_id", "dh_utc", "temperature", "pluie_1h", "pluie_3h", "vent_moyen", "vent_rafales"}
    if not required.issubset(reader.fieldnames or []) or len(set(reader.fieldnames)) != len(reader.fieldnames):
        raise ValueError("Colonnes CSV invalides")
    rows = {}
    sid = None
    for i, row in enumerate(reader):
        if i >= MAX_ROWS:
            raise ValueError("Trop de releves")
        if i == 0 and row.get("station_id") == "string":
            continue
        if None in row or any(v is None for v in row.values()):
            raise ValueError("Ligne CSV invalide")
        station = row["station_id"]
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", station):
            raise ValueError("Identifiant station invalide")
        if sid is None:
            sid = station
        if sid != station:
            raise ValueError("Une seule station par import")
        stamp = dt.datetime.strptime(row["dh_utc"], "%Y-%m-%d %H:%M:%S")
        if stamp.date() > today:
            raise ValueError("Date future")
        if stamp in rows and rows[stamp] != row:
            raise ValueError("Doublon contradictoire")
        rows[stamp] = row
    if not rows:
        raise ValueError("CSV vide")
    if (max(rows)-min(rows)).days > 31:
        raise ValueError("Periode maximale: 31 jours")
    if not any(re.match(r"^#\s*"+re.escape(sid)+r"\s*:", l) for l in meta):
        raise ValueError("Station absente des metadonnees")
    return sid, sorted(rows.items())

def station_open(sid):
    req = Request(CAT, headers={"User-Agent": "KFS-METEO-CSV/1.0", "Accept": "application/json"})
    with urlopen(req, timeout=20) as response:
        if not response.geturl().startswith("https://www.infoclimat.fr/"):
            raise ValueError("Source catalogue inattendue")
        raw = response.read(15000001)
    if len(raw)>15000000:
        raise ValueError("Catalogue trop volumineux")
    for f in json.loads(raw)["features"]:
        p = f["properties"]
        if str(p.get("id")) != sid:
            continue
        lic = p.get("license") or {}
        if p.get("country") != "FR" or lic.get("source") != "infoclimat.fr" or str(lic.get("code")) not in ("0","1"):
            raise ValueError("Station hors France ou licence non ouverte")
        lon, lat = map(float, f["geometry"]["coordinates"][:2])
        if not (-5.8<=lon<=10.1 and 41<=lat<=51.6):
            raise ValueError("Station hors zone KFS")
        return sid, lat, lon, str(lic["code"])
    raise ValueError("Station inconnue du catalogue")

def _archive():
    path = BASE / "climatologie.py"
    spec = importlib.util.spec_from_file_location("kfs_archive", path)
    if spec is None or spec.loader is None:
        raise ValueError("Script climatologique absent")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

def _records(sid, rows, today, summary):
    days = sorted({t.date() for t,r in rows})
    stamps = {t for t,r in rows}
    records = []
    for day in days:
        if day >= today or dt.datetime.combine(day+dt.timedelta(days=1),dt.time()) not in stamps:
            continue
        stats = summary(rows,day)
        if stats[0] is None and stats[3] is None and stats[5] is None and stats[7] is None:
            continue
        records.append((sid,str(day),*stats))
    return records, [str(d) for d in days if str(d) not in {r[1] for r in records}]

def importer_csv_infoclimat(csv_text: str, appliquer: bool = False) -> dict:
    """Analyse un CSV Open Data Infoclimat, une station ouverte de France a la fois.
    Simulation par defaut. appliquer=true ajoute uniquement les nouvelles journees UTC,
    sans remplacer les donnees existantes ni modifier les lots de collecte."""
    today = dt.datetime.now(dt.timezone.utc).date()
    sid, rows = parse_csv(csv_text, today)
    station = station_open(sid)
    module = _archive()
    records, excluded = _records(sid,rows,today,module.day_summary)
    result = {"station":sid,"releves_uniques":len(rows),"jours_validables":len(records),
              "jours_exclus":excluded,"bilans":[{"date":r[1],"tn":r[2],"tx":r[3],"heures_temperature":r[4],"pluie":r[5],"methode_pluie":r[6]} for r in records]}
    if not appliquer:
        return dict(result,statut="Simulation; aucune ecriture")
    if not records:
        return dict(result,statut="Aucune journee validable")
    dbpath = BASE / "climatologie_journaliere.sqlite"
    if not dbpath.is_file() or dbpath.is_symlink():
        raise ValueError("Base climatologique absente ou invalide")
    with (BASE/".climatologie.lock").open("a") as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            return dict(result,statut="Collecte en cours; reessayer plus tard")
        with sqlite3.connect(dbpath,timeout=15) as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT INTO stations(id,lat,lon,license) VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET license=excluded.license",station)
            before=db.total_changes
            db.executemany("INSERT INTO daily(station,day,tn,tx,temp_hours,rain,rain_method,wind,wind_hours,gust,gust_utc,gust_hours) VALUES(?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(station,day) DO NOTHING", records)
            inserted=db.total_changes-before
        result.update(statut="Import termine",jours_ajoutes=inserted,jours_deja_presents=len(records)-inserted)
        try:
            if module.DB.resolve()!=dbpath.resolve():
                raise ValueError("Archive incompatible")
            with sqlite3.connect(dbpath,timeout=15) as db:
                eligible=db.execute("SELECT COUNT(*) FROM stations").fetchone()[0]
                module.report(db,0,eligible,"Import CSV Infoclimat; donnees journalieres UTC, sans ecrasement")
            result["rapport"]="Actualise"
        except Exception:
            result["rapport"]="Import enregistre; actualisation du rapport echouee"
    return result
