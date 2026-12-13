"""Show what was recovered during outages, separately from climatological totals."""
import hashlib
import json
from datetime import date, datetime, timezone

from backfill_2026 import product, read
from catalogue_2026 import bounds, gaps
from collect import PRODUCT_TIME


def station_hashes(entries, coordinates):
    """Match the exact station order used to build a resumable hits array."""
    hashes = {}
    seen = set()
    for _, (ids, _) in reversed(entries):
        ordered = tuple(ids)
        if ordered in seen:
            continue
        seen.add(ordered)
        if not ordered or not all(s in coordinates for s in ordered):
            continue
        stations = [(s, float(coordinates[s][2]), float(coordinates[s][1])) for s in ordered]
        digest = hashlib.sha256(json.dumps(stations, separators=(",", ":")).encode()).hexdigest()
        hashes[digest] = ordered
    return hashes


def recovered(day, state, hashes):
    """Only exhausted catalogues. Never infer a zero during an unobserved interval."""
    data = product("progress", day)
    ids = hashes.get(data.get("stations_sha256"))
    start, stop = bounds(day)
    names, counts = data.get("products"), data.get("hits")
    if (state.get("reason") != "catalogue" or not ids
            or data.get("start_utc") != start.isoformat() or data.get("end_utc") != stop.isoformat()
            or not isinstance(names, list) or not 1 <= len(names) <= 170
            or not all(isinstance(n, str) and "+LI-2-LFL-" in n for n in names)
            or len(set(names)) != len(names)
            or not isinstance(counts, list) or len(counts) != len(ids)
            or any(type(v) is not int or v < 0 for v in counts)):
        return None
    spans = []
    for name in names:
        match = PRODUCT_TIME.search(name)
        if not match:
            return None
        a, b = [datetime.strptime(s, "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)
                for s in match.groups()]
        if min(b, stop) <= max(a, start):
            return None
        spans.append((a, b))
    gap = gaps(day, spans)
    if (not gap or gap["map_eligible"]
            or gap["coverage_fraction"] != state.get("coverage", gap["coverage_fraction"])
            or gap["max_gap_seconds"] != state.get("max_gap_seconds", gap["max_gap_seconds"])):
        return None
    return {**gap, "station_count": len(ids), "products": len(names),
            "stations_with_flashes": {s: v for s, v in zip(ids, counts) if v > 0}}


def add_outages(periods, entries, coordinates, retry_path):
    """Supplementary dates do not enter dates, rows, partial_dates or station series."""
    retries = read(retry_path)
    present = {d for d, _ in entries}
    hashes = station_hashes(entries, coordinates)
    for key, state in sorted(retries.items()):
        if key in present or not key.startswith("2026-") or key[5:7] not in periods:
            continue
        try:
            day = date.fromisoformat(key)
            if str(day) != key or not isinstance(state, dict):
                continue
            extra = recovered(day, state, hashes)
            if extra:
                periods[key[5:7]].setdefault("excluded_dates", {})[key] = extra
        except (ValueError, KeyError, TypeError):
            print("Fichier de reprise à vérifier", key, flush=True)
