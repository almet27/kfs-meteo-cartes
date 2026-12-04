"""Backfill ICON on the exact archived KFS sample, preserving existing scores."""
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
import build_model_skill as skill
import build_model_regimes as regimes

ROOT = Path("data/model-skill")

def merge(month, module, is_regime):
    path = ROOT / (month + ("-regimes" if is_regime else "") + ".json")
    old = json.loads(path.read_text())
    key = "regimes" if is_regime else "metrics"
    value_key = "index_mae_hpa" if is_regime else "series"
    if all(all(v is not None for v in group.get(value_key, {}).get("icon", [])[:6])
           and len(group.get(value_key, {}).get("icon", [])) >= 6
           for group in old[key].values()):
        print("ICON already available", path, flush=True)
        return
    dates = old["run_dates"]
    if not dates or any(not day.startswith(month + "-") for day in dates):
        raise ValueError(f"Invalid archived run dates: {path}")
    if not is_regime and old.get("sites") != [s[0] for s in skill.SITES]:
        raise ValueError("Archived sites differ")
    if is_regime and old.get("points") != {k: list(v) for k,v in regimes.POINTS.items()}:
        raise ValueError("Archived regime points differ")
    # Use only IFS as the reference model for reproducing the already published
    # full sample. Never replace the original baseline or its generation ID.
    module.RUN_DAYS = tuple(int(d[-2:]) for d in dates)
    module.models_for_month = lambda _: {"ifs": old["models"]["ifs"]}
    module.optional_models_for_month = lambda _: {"icon": skill.ICON_ID}
    new = module.build(month, datetime.now(timezone.utc).date())
    if new["run_dates"] != dates:
        raise ValueError(f"Could not reproduce archived runs: {path}")
    count = 0
    for name, group in old[key].items():
        fresh = new[key][name]
        series, ns = [None]*15, [0]*15
        score, matrices = [None]*15, [{"tp":0,"tn":0,"fp":0,"fn":0} for _ in range(15)]
        for i in range(7):
            expected = len(dates)*(4 if is_regime else len(skill.SITES))
            n = group["n"][i]
            ref = group[value_key]["ifs"][i]
            ref_new = fresh[value_key]["ifs"][i]
            if n != expected or fresh["n"][i] != n or ref is None or ref_new is None or abs(ref-ref_new)>0.00101:
                print("Baseline not reproduced", month, name, i+1, n, ref, ref_new, flush=True)
                continue
            if is_regime and any(group[f][i] != fresh[f][i] for f in ("event_n","nonevent_n")):
                print("ERA5 event sample differs", month, name, i+1, flush=True)
                continue
            v = fresh[value_key]["icon"][i]
            ni = fresh["n_by_model"]["icon"][i]
            if v is None or ni != n:
                print("ICON incomplete common sample", month, name, i+1, ni, n, flush=True)
                continue
            series[i], ns[i] = v, ni
            count += 1
            if is_regime:
                score[i] = fresh["scores_pct"]["icon"][i]
                matrices[i] = fresh["confusion"]["icon"][i]
        group[value_key]["icon"] = series
        group.setdefault("n_by_model", {})["icon"] = ns
        if is_regime:
            group["scores_pct"]["icon"] = score
            group["confusion"]["icon"] = matrices
    if not count:
        raise ValueError(f"No matching verified ICON scores: {path}")
    old["models"]["icon"] = skill.ICON_ID
    old["icon_run_dates"] = new["icon_run_dates"]
    old["icon_attempted_utc"] = datetime.now(timezone.utc).isoformat()
    old.setdefault("notes", []).append("ICON Global J+1 à J+7 : ajout sur l'échantillon historique intégral reproduit (IFS, ERA5, mêmes runs, lieux et échéances). Les anciens scores et leur identifiant de génération sont conservés.")
    path.write_text(json.dumps(old, ensure_ascii=False, indent=2)+"\n")
    print("ICON verified cells", path, count, flush=True)

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--month", required=True)
    args = parser.parse_args()
    if args.month < "2026-04":
        raise SystemExit("Outside ICON archive")
    merge(args.month, skill, False)
    merge(args.month, regimes, True)
