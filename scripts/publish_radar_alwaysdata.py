#!/usr/bin/env python3
"""Publish KFS radar HD on a POSIX host without GitHub API calls.
Run with a private working directory and an explicitly configured public output.
"""
import argparse
import fcntl
import json
import os
import re
import tempfile
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import patch

import kfs_mf_radar_hd as radar

SOURCE = "Météo-France ACRR 500m"
PROJECTION = "KFS-stations-730x735-v2"
ASSET_RE = re.compile(r"radar-\d{12}-(730|1460|2920)\.png\Z")

def utc(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)

def atomic(path, data):
    fd, name = tempfile.mkstemp(prefix=".radar-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(name, 0o644)
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)

def read_frames(out, now):
    try:
        doc = json.loads((out / "manifest.json").read_text())
        if doc.get("schema") != 1 or doc.get("source") != SOURCE or doc.get("web_projection") != PROJECTION:
            return {}
    except (OSError, ValueError):
        return {}
    rows = {}
    for row in doc.get("web_frames", []):
        try:
            t = utc(row["observation_utc"])
            names = [row[k] for k in ("file", "mobile_file", "hd_file")]
            expected = [f"radar-{t:%Y%m%d%H%M}-{w}.png" for w in (730, 1460, 2920)]
            if names == expected and timedelta(0) <= now-t <= timedelta(minutes=45) and all((out/n).is_file() for n in names):
                rows[t] = row
        except (KeyError, TypeError, ValueError):
            continue
    return rows

def publish(out):
    out.mkdir(parents=True, exist_ok=True)
    with (out / ".publish.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Radar publication already running", flush=True)
            return
        now = datetime.now(timezone.utc)
        rows = read_frames(out, now)
        with tempfile.TemporaryDirectory(prefix="kfs-radar-") as work:
            stage = Path(work)
            # Download and validate using the existing official ODIM decoder.
            payload, t = radar.get()
            now = datetime.now(timezone.utc)
            if not timedelta(0) <= now-t <= timedelta(minutes=20):
                raise ValueError("Radar observation not fresh")
            if rows and t < max(rows):
                raise ValueError("Radar source moved backwards")
            if t in rows:
                print("Radar already published", t.isoformat(), flush=True)
                return
            parsed = radar.parse(payload, t)
            del payload
            stamp = t.strftime("%Y%m%d%H%M")
            names = {}
            for width, height in ((730,735),(1460,1470),(2920,2940)):
                name = f"radar-{stamp}-{width}.png"
                path = stage / name
                image = radar.render(parsed, width, height)
                try:
                    image.save(path, optimize=True)
                finally:
                    image.close()
                names[width] = name
            # All three images must finish before the rolling manifest changes.
            for name in names.values():
                atomic(out/name, (stage/name).read_bytes())
            rows[t] = {"observation_utc":t.isoformat(),"file":names[730],
                       "mobile_file":names[1460],"hd_file":names[2920]}
            frames = [rows[k] for k in sorted(rows) if timedelta(0)<=now-k<=timedelta(minutes=45)][-8:]
            doc = {"schema":1,"source":SOURCE,"web_projection":PROJECTION,
                   "web_frames":frames,"derniere_observation_utc":frames[-1]["observation_utc"],
                   "interval_minutes":5,"native_resolution_m":500,"unit":"mm",
                   "render_unit":"mm/h equivalent over 5 min","coverage":"grey = missing"}
            atomic(out/"manifest.json", json.dumps(doc, ensure_ascii=False, indent=2).encode())
            # Retain old frames for two hours so cached manifests keep working.
            for path in out.iterdir():
                if ASSET_RE.fullmatch(path.name):
                    stamp = datetime.strptime(path.name[6:18], "%Y%m%d%H%M").replace(tzinfo=timezone.utc)
                    if now-stamp > timedelta(hours=2):
                        path.unlink(missing_ok=True)
            print("LIVE RADAR", doc["derniere_observation_utc"], len(frames), flush=True)

def self_test():
    from PIL import Image
    with tempfile.TemporaryDirectory() as work:
        out = Path(work)
        t = datetime.now(timezone.utc).replace(second=0,microsecond=0)
        t -= timedelta(minutes=t.minute%5)
        with patch.object(radar,"get",return_value=(b"mock",t)), patch.object(radar,"parse",return_value=None), patch.object(radar,"render",side_effect=lambda p,w,h:Image.new("RGBA",(2,2))):
            publish(out)
            original = (out/"manifest.json").read_bytes()
            publish(out)
            assert (out/"manifest.json").read_bytes()==original
            rows=read_frames(out,datetime.now(timezone.utc))
            assert list(rows)==[t]
        with patch.object(radar,"get",side_effect=RuntimeError("simulated source failure")):
            try: publish(out)
            except RuntimeError: pass
            else: raise AssertionError("Expected failure")
            assert (out/"manifest.json").read_bytes()==original
        print("Radar publication mock checks passed")

if __name__ == "__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--output",type=Path)
    p.add_argument("--self-test",action="store_true")
    args=p.parse_args()
    if args.self_test: self_test()
    elif args.output is None: p.error("--output required")
    else:
        if not os.environ.get("METEOFRANCE_API_KEY"): p.error("METEOFRANCE_API_KEY missing")
        publish(args.output.resolve())
