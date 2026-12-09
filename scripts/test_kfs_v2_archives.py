#!/usr/bin/env python3
"""Read-only KFS V2 regression on frozen real archives, no network or GRIB dependencies.

Loads the exact pure functions from the experimental generator by AST so
the production module's expensive plotting / retrieval imports are not needed.
This is not an independent forecast skill backtest against ERA5.
"""
import ast
import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import sys

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"

def load_selected(path, names, constants, namespace):
    tree = ast.parse(path.read_text(), filename=str(path))
    selected = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in names:
            selected.append(node)
        elif isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id in constants for target in node.targets
        ):
            selected.append(node)
    exec(compile(ast.Module(body=selected, type_ignores=[]), str(path), "exec"), namespace)
    assert set(names) <= namespace.keys()

def main():
    regimes = {}
    load_selected(SCRIPTS / "build_model_regimes.py", {"features"}, {"POINTS"}, regimes)
    # The diagnostic imports exactly these definitions at call time.
    sys.modules["build_model_regimes"] = SimpleNamespace(
        POINTS=regimes["POINTS"], features=regimes["features"])
    env = {"math": math, "json": json, "datetime": datetime,
           "timedelta": timedelta, "timezone": timezone, "STEPS": tuple(range(24, 361, 24))}
    load_selected(SCRIPTS / "generate_kfs_consensus.py",
        {"utc", "paired_errors", "normalize", "adaptive_weights", "long_range_diagnostics"},
        {"SKILL_IDS", "SKILL_REGIMES", "STALE_IFS_FACTOR"}, env)
    reports = []
    for month in ("2026-10", "2026-09", "2026-08"):
        d = json.loads((ROOT / "data/model-skill" / (month + "-regimes.json")).read_text())
        assert d["period"] == month and len(d["run_dates"]) == 8
        reports.append((month, d["regimes"], {}))
    models = ("ifs", "aifs-single", "gfs")
    for step in (168, 240, 336, 360):
        for report in reports:
            errors = env["paired_errors"](report, step, models)
            assert errors is not None, (report[0], step)
        prior = dict(zip(models, (.2, .3, .5)))
        w, meta = env["adaptive_weights"](step, prior, lambda a,b: 1., 0, reports)
        assert meta["status"] == "adaptive" and abs(sum(w.values()) - 1) < 1e-9
        assert all(v >= 0 for v in w.values())
        assert meta["paired_samples_per_month"] == (8 if step == 360 else 32)
        assert meta["adaptation_share"] == (.5 if step == 360 else 1.)
        print("Real archived skill", step, meta["paired_samples_per_month"], w)
    # A missing verifying case must not be silently accepted.
    bad = json.loads(json.dumps(reports[0][1]))
    bad["flux_zonal"]["n_by_model"]["gfs"][-1] = 7
    assert env["paired_errors"](("bad", bad, {}), 360, models) is None
    assert env["adaptive_weights"](360, prior, lambda a,b: 1., 0, reports[:2])[1]["status"] == "fallback"
    archive = ROOT / "data/kfs-model-verification"
    run = datetime(2026, 12, 9, 12, tzinfo=timezone.utc)
    current = json.loads((archive / "2026120912.json").read_text())
    assert env["utc"](current["run_utc"]) == run
    for step in (168, 240, 336, 360):
        sample = current["samples"][str(step)]
        weights = current["details"][str(step)]["weights"]
        diagnostic = env["long_range_diagnostics"](run, step, sample, weights, archive)
        assert diagnostic["status"] == "experimental"
        for regime in diagnostic["regime_support"].values():
            assert 0 <= regime["weighted_support"] <= 1
        if step < 360:
            assert diagnostic["revision_status"] == "available", step
            for item in diagnostic["same_valid_time_revisions"]:
                assert env["utc"](item["valid_utc"]) == run + timedelta(hours=step)
                assert env["utc"](item["previous_run_utc"]) + timedelta(hours=item["previous_lead_hours"]) == run + timedelta(hours=step)
        else:
            assert diagnostic["revision_status"] == "no_comparable_archived_lead"
        print("Real archive diagnostics", step, diagnostic["revision_status"], len(diagnostic["same_valid_time_revisions"]))
    print("KFS V2 offline archive regression passed; scientific skill improvement remains unproven.")

if __name__ == "__main__":
    main()
