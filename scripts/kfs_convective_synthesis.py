#!/usr/bin/env python3
"""Publish synthesis metadata from the exact same generated ingredient arrays.
No additional IFS retrieval or independent threshold table.
"""
import json
from datetime import datetime,timedelta
import numpy as np
from kfs_convective_france import OUT,environment

def main():
    path=OUT/"latest.json"
    catalog=json.loads(path.read_text())
    run=datetime.fromisoformat(catalog["run_utc"])
    for k,entry in catalog["steps"].items():
        step=int(k)
        with np.load(OUT/f"ingredients-h{step:03d}.npz") as d:
            grade=d["severe_environment"]
            cp=d["convective_3h_mm"]
            expected=environment(d["mucape_jkg"],d["shear_10m_6km_ms"])
            if not np.allclose(grade,expected,equal_nan=True):
                raise ValueError("Inconsistent synthesis classes")
        cp_cov=float(np.isfinite(cp).mean()); grade_cov=float(np.isfinite(grade).mean())
        print(f"KFS synthesis H+{step:03d}: convective={cp_cov:.3f}, environment={grade_cov:.3f}")
        if min(cp_cov,grade_cov)<.9:
            entry["synthesis"]={"file":None,"status":"insufficient_coverage","convective_coverage":cp_cov,"environment_coverage":grade_cov,"conditional_only":True,"thresholds_calibrated":False}
            continue
        name=entry["maps"]["severe_environment"]["file"]
        if not name or not (OUT/name).is_file():raise ValueError("Synthesis map missing")
        np.savez_compressed(OUT/f"synthesis-h{step:03d}.npz",conditional_class=grade,convective_mm_3h=cp)
        entry["synthesis"]={"file":name,"conditional_only":True,"thresholds_calibrated":False,
            "classes":["Non marqué","Faible","Favorable","Très favorable"],
            "convective_interval_utc":[(run+timedelta(hours=step-3)).isoformat(),entry["valid_utc"]],
            "convective_signal_threshold_mm":.2,"not_tornado_hail_probability":True}
    path.write_text(json.dumps(catalog,indent=2,ensure_ascii=False)+"\n")
if __name__=="__main__":main()
