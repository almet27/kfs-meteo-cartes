#!/usr/bin/env python3
"""Low-cost KFS gate: poll native ECMWF files before installing GRIB tools."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
import argparse
import json

from publish_discord_runs import ecmwf_first_source, wmo_supported, wmo_ready

ROOT = Path("forecast-maps/europe")
MANIFEST = ROOT / "kfs-model-metadata.json"
STEPS = tuple(range(24, 361, 24))
IFS_SHORT_MAX = 90
IFS_MAX = 360


def utc(value):
    return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(timezone.utc)


def ifs_plan(run):
    """Preserve native valid times and the existing short-cycle policy."""
    short = run.hour in (6, 18)
    return {s: (run, s) if not short or s <= IFS_SHORT_MAX else
            (run - timedelta(hours=6), s + 6)
            for s in STEPS if not short or s <= IFS_SHORT_MAX or s + 6 <= IFS_MAX}


def native_ecmwf_ready(model, run, lead):
    if ecmwf_first_source(model, run, lead) is not None:
        return True
    if model == "ifs" and wmo_supported(run, lead):
        return wmo_ready(run, lead)
    return False


def fresh_ifs_ready(run, probe=native_ecmwf_ready):
    """A new KFS cycle must see native IFS from its own cycle, not an old IFS."""
    with ThreadPoolExecutor(max_workers=3) as pool:
        return any(list(pool.map(lambda s: probe("ifs", run, s), STEPS[:3])))


def pending_steps(old, run):
    previous = utc(old["run_utc"]) if old.get("run_utc") else None
    runs = old.get("runs_utc", {}).get("kfs", {})
    details = old.get("details", {})
    return [s for s in STEPS if not (
        run == previous and runs.get(str(s), old.get("run_utc")) == run.isoformat()
        and str(s) in details
        and details[str(s)].get("publication_status") != "provisional"
        and "graphcast" not in details[str(s)].get("weights", {})
    )]


def has_ready_step(run, old, probe=native_ecmwf_ready):
    previous = utc(old["run_utc"]) if old.get("run_utc") else None
    needed = pending_steps(old, run)
    if not needed:
        return False
    if previous is None or run > previous:
        if not fresh_ifs_ready(run, probe):
            return False
    plan = ifs_plan(run)

    def ready(step):
        # The short-cycle +360h exception is unchanged. The fresh-cycle
        # IFS gate above still applies before starting any new run.
        if step in plan:
            source, lead = plan[step]
            if not probe("ifs", source, lead):
                return False
        return probe("aifs-single", run, step)

    # Check early steps first, but do not hide a later ready step behind a gap.
    # GFS and exact field validity remain checked by the full calculator.
    with ThreadPoolExecutor(max_workers=4) as pool:
        for i in range(0, len(needed), 4):
            if any(list(pool.map(ready, needed[i:i+4]))):
                return True
    return False


def detect(now, old, probe=native_ecmwf_ready):
    cycle = now.replace(hour=now.hour // 6 * 6, minute=0, second=0, microsecond=0)
    previous = utc(old["run_utc"]) if old.get("run_utc") else None
    # A partially published cycle has already passed the fresh IFS gate.
    # Delegate recovery to the calculator, which checks all source hints and
    # validates exact native GRIB fields before publishing. Do not let a
    # newer-cycle network probe or transient HEAD failure block recovery.
    if previous is not None and timedelta(0) <= now - previous <= timedelta(hours=12) and pending_steps(old, previous):
        print("KFS_ECMWF_GATE_RESUME", previous.isoformat(), flush=True)
        return True
    cached = lru_cache(maxsize=256)(probe)
    for lag in (0, 6, 12):
        run = cycle - timedelta(hours=lag)
        if previous is not None and run < previous:
            continue
        if has_ready_step(run, old, cached):
            print("KFS_ECMWF_GATE_READY", run.isoformat(), flush=True)
            return True
    print("KFS_ECMWF_GATE_WAIT: no new eligible native ECMWF step", flush=True)
    return False


def self_test():
    run = datetime(2026, 12, 7, 6, tzinfo=timezone.utc)
    oldrun = run - timedelta(hours=6)
    # A previous long IFS and current AIFS alone cannot launch the new cycle.
    assert not has_ready_step(run, {}, lambda m, r, s: m != "ifs" or r == oldrun)
    # A later current IFS lead can open the gate even if +24h is absent.
    assert has_ready_step(run, {}, lambda m, r, s: m != "ifs" or (r == run and s == 48))
    # A partial cycle can continue on a later lead; the short +360h exception
    # only applies after a cycle was started with fresh IFS.
    old = {"run_utc": run.isoformat(), "runs_utc": {"kfs": {str(s): run.isoformat() for s in STEPS[:-1]}},
           "details": {str(s): {"publication_status": "final"} for s in STEPS[:-1]}}
    assert has_ready_step(run, old, lambda m, r, s: m == "aifs-single" and s == 360)
    old["runs_utc"]["kfs"]["360"] = run.isoformat()
    old["details"]["360"] = {"publication_status": "final"}
    assert not has_ready_step(run, old, lambda *args: True)
    # A partially published cycle must be retried even when HEAD probes fail.
    old["runs_utc"]["kfs"].pop("360")
    old["details"].pop("360")
    assert detect(run + timedelta(hours=7), old, lambda *args: False)
    assert not detect(run + timedelta(hours=13), old, lambda *args: False)
    from unittest.mock import patch
    with patch(__name__+".ecmwf_first_source", return_value=None), patch(__name__+".wmo_ready", return_value=True):
        assert native_ecmwf_ready("ifs", run, 24)
        assert not native_ecmwf_ready("aifs-single", run, 24)
        assert not native_ecmwf_ready("ifs", run, 360)
    print("KFS ECMWF gate tests passed", flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--github-output")
    args = parser.parse_args()
    if args.self_test:
        self_test()
        return
    old = json.loads(MANIFEST.read_text()) if MANIFEST.exists() else {}
    ready = detect(datetime.now(timezone.utc), old)
    if args.github_output:
        with open(args.github_output, "a", encoding="utf-8") as f:
            f.write("ready=" + ("true" if ready else "false") + "\n")


if __name__ == "__main__":
    main()
