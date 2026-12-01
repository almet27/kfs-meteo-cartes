"""Rolling archive of the existing Météo-France hourly observation manifest.

Only completed periods, exact station IDs and complete hourly samples are used.
The result is a separate provisional product, never an official daily archive.
"""
import argparse
import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

UTC = timezone.utc
HOUR = timedelta(hours=1)
DAY = timedelta(days=1)
FIELDS = ["tn", "tx", "tm", "rr", "gust", "wind", "gustUtc"]

def stamp(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")

def hour(s):
    try:
        t = datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(UTC)
        return t if not (t.minute or t.second or t.microsecond) else None
    except (ValueError, TypeError, AttributeError):
        return None

def number(v, lo, hi):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and lo <= v <= hi else None

def ingest(store, manifest, now):
    h = manifest.get("web_history", {})
    if h.get("schema") != 1 or len(h.get("times", [])) != 24:
        raise ValueError("Invalid live history schema")
    times = [hour(t) for t in h["times"]]
    if any(t is None for t in times) or len(set(times)) != 24 or times != sorted(times):
        raise ValueError("Invalid hourly timestamps")
    for row in h.get("stations", []):
        if not isinstance(row, list) or len(row) != 5:
            continue
        sid = str(row[2])
        if not sid.isdigit() or len(sid) not in (7, 8) or len(row[4]) != 24:
            continue
        sid = sid.zfill(8)
        target = store.setdefault(sid, {})
        for t, values in zip(times, row[4]):
            if t > now or t < now - 7 * DAY or not isinstance(values, list) or len(values) != 3:
                continue
            key = stamp(t)
            v = [number(values[0], -60, 60), number(values[1], 0, 360), number(values[2], 0, 400)]
            old = target.get(key, [None, None, None])
            target[key] = [x if x is not None else old[i] for i, x in enumerate(v)]
    return store

def samples(series, start, count, col):
    vals = [series.get(stamp(start+i*HOUR), [None]*3)[col] for i in range(count)]
    return vals if all(v is not None for v in vals) else None

def build(store, now):
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    stations = {}
    for sid, series in store.items():
        rows = []
        for back in range(6, 0, -1):
            d = midnight-back*DAY
            # TN/TX here are extrema of hourly samples, NOT exact sensor extrema.
            tn = samples(series, d-6*HOUR, 25, 0)
            tx = samples(series, d+6*HOUR, 25, 0)
            tm = samples(series, d, 24, 0)
            rr = samples(series, d+7*HOUR, 24, 2)  # 06 UTC J -> 06 UTC J+1
            gust = samples(series, d+HOUR, 24, 1)
            row = [d.date().isoformat(), min(tn) if tn else None, max(tx) if tx else None,
                   round(sum(tm)/24, 2) if tm else None, round(sum(rr), 2) if rr else None,
                   max(gust) if gust else None, None, None]
            if any(v is not None for v in row[1:6]):
                rows.append(row)
        if rows:
            stations[sid] = rows
    return {"schema": 1, "generated_utc": stamp(now), "source": "Météo-France / API Package Observations; agrégats horaires provisoires KFS",
            "fields": FIELDS, "stations": stations}

def self_test():
    now = datetime(2026, 12, 1, 8, tzinfo=UTC)
    d = now.replace(hour=0)-DAY
    series = {stamp(d-6*HOUR+i*HOUR): [float(i), 40.0, 0.5] for i in range(37)}
    r = build({"61214002": series}, now)["stations"]["61214002"][-1]
    assert r == ["2026-11-30", 0.0, 36.0, 17.5, 12.0, 40.0, None, None], r
    series[stamp(d+8*HOUR)][2] = None
    assert build({"61214002": series}, now)["stations"]["61214002"][-1][4] is None
    assert build({}, now)["stations"] == {}
    print("Self-test OK: UTC windows, missing rainfall, no extrapolation.")

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--self-test", action="store_true")
    p.add_argument("--state", default="hourly-state.json")
    p.add_argument("--output", default="daily-provisional.json")
    p.add_argument("manifests", nargs="*")
    a = p.parse_args()
    if a.self_test:
        self_test()
        return
    now = datetime.now(UTC)
    state = Path(a.state)
    store = {}
    if state.exists():
        prev = json.loads(state.read_text())
        if prev.get("schema") != 1 or not isinstance(prev.get("stations"), dict):
            raise ValueError("Invalid saved state; refusing to overwrite")
        store = prev["stations"]
    for path in a.manifests:
        ingest(store, json.loads(Path(path).read_text()), now)
    cutoff = stamp(now-7*DAY)
    store = {sid:{t:v for t,v in series.items() if t >= cutoff} for sid,series in store.items()}
    store = {sid:series for sid,series in store.items() if series}
    if not store:
        raise ValueError("No observations; refusing to publish empty state")
    output = build(store, now)
    state.write_text(json.dumps({"schema":1,"stations":store}, separators=(",", ":"), allow_nan=False))
    Path(a.output).write_text(json.dumps(output, ensure_ascii=False, separators=(",", ":"), allow_nan=False))
    print("Hourly stations:", len(store), "provisional stations:", len(output["stations"]))
    print("L AIGLE provisional:", output["stations"].get("61214002", []))

if __name__ == "__main__":
    main()
