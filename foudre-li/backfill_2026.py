"""Plan and resume the KFS 2026 LI archive. Only archive_station decodes data."""
import json
import os
import subprocess
import sys
from calendar import monthrange
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from collect import COLLECTION
from parallax import METHOD

ROOT = Path("data/eumetsat-li")
RETRIES = ROOT / "progress" / "retry-2026.json"
PARIS = ZoneInfo("Europe/Paris")


def read(path):
    try:
        data = json.loads(path.read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def product(folder, day):
    data = read(ROOT / folder / f"{day}.json")
    if (data.get("schema") == 1 and data.get("date") == str(day)
            and data.get("parallax") == METHOD and data.get("radius_km") == 15):
        return data
    return {}


def complete(day):
    d = product("daily", day)
    return (d.get("complete") is True and d.get("pilot") is False
            and .995 <= d.get("coverage_fraction", 0) <= 1
            and 0 <= d.get("max_gap_seconds", 9999) <= 30)


def usable(d):
    return (d.get("complete") is False and d.get("pilot") is False
            and .99 <= d.get("coverage_fraction", 0) <= 1
            and 0 <= d.get("max_gap_seconds", 9999) <= 900)


def missing(now):
    # archive_station requires two hours after the end of the Paris day.
    last = (now.astimezone(timezone.utc) - timedelta(hours=2)).astimezone(PARIS).date()
    stop = min(last, date(2027, 1, 1))
    start = date(2026, 1, 1)
    days = (start + timedelta(days=i) for i in range((stop - start).days))
    return [day for day in days if not complete(day)]


def plan(now, n):
    """Keep the daily feed, then finish the closest closed months in order."""
    if not 0 <= n <= 93:
        raise ValueError("backlog_days hors limites")
    due = missing(now)
    retries = read(RETRIES)
    ready = [d for d in due if retries.get(str(d), {}).get("after", 0) <= now.timestamp()]
    partial, counts = set(), {}
    for d in ready:
        saved = product("progress", d).get("products", [])
        counts[d] = len(set(saved)) if isinstance(saved, list) and len(saved) <= 170 else 0
        if usable(product("partial", d)):
            partial.add(d)
    today = now.astimezone(PARIS).date()
    recent = today - timedelta(days=7)
    latest = next((d for d in reversed(ready)
                   if d >= recent and not counts[d] and d not in partial and str(d) not in retries), None)
    if not latest:
        latest = next((d for d in reversed(ready) if d >= recent and d not in partial), None)
    if not n:
        return [latest] if latest else []

    # This catalogue is a planning hint only. The actual downloads, including
    # subsequent repairs by the provider, are always checked independently.
    report = read(ROOT / "catalogue-2026.json")
    months = report.get("months", {}) if (report.get("schema") == 1
              and report.get("source") == COLLECTION
              and report.get("timezone") == "Europe/Paris") else {}

    def month_key(m):
        end = date(2026, m, monthrange(2026, m)[1])
        closed = datetime.combine(end + timedelta(days=1), datetime.min.time(), PARIS)
        released = closed.astimezone(timezone.utc) + timedelta(hours=2) <= now
        info = months.get(f"2026-{m:02d}", {})
        gaps = info.get("gaps")
        known = (isinstance(gaps, dict) and info.get("days") == end.day
                 and info.get("potentially_complete") == end.day - len(gaps)
                 and all(isinstance(v, dict) and type(v.get("map_eligible")) is bool
                         for v in gaps.values()))
        # Prioritise months which can be fully validated, then those with a
        # usable map for every date. Still process every day with an outage.
        rank = 2
        if known:
            rank = 0 if not gaps else 1 if all(v["map_eligible"] for v in gaps.values()) else 3
        left = sum(d.month == m and retries.get(str(d), {}).get("reason") != "catalogue"
                   for d in due)
        on_map = sum(d.month == m for d in partial)
        return (not released, rank, left, len(gaps) if known else 0, -on_map,
                not 4 <= m <= 9, m)

    def within_month(d):
        # Try existing snapshots first. Once retried they go behind new days,
        # even if a failed catalogue request left no snapshot at all.
        state = retries.get(str(d), {})
        return (str(d) in retries, d not in partial, not counts[d],
                state.get("after", 0), -counts[d], d.day)

    groups = {}
    for d in ready:
        if d != latest:
            groups.setdefault(d.month, []).append(d)
    history = [d for m in sorted(groups, key=month_key)
               for d in sorted(groups[m], key=within_month)][:n]
    # Let the first quick repair publish before the longer daily download.
    pos = 1 if history and (counts[history[0]] or history[0] in partial) else 0
    if latest:
        history.insert(pos, latest)
    return history


def record(day, now):
    retries = read(RETRIES)
    daily = ROOT / "daily" / f"{day}.json"
    partial = ROOT / "partial" / daily.name
    if complete(day):
        retries.pop(str(day), None)
        partial.unlink(missing_ok=True)
        print("VALIDÉ", day, flush=True)
    else:
        d = product("daily", day)
        old = product("partial", day)
        if usable(d) and (not usable(old) or d["coverage_fraction"] >= old["coverage_fraction"]):
            partial.parent.mkdir(parents=True, exist_ok=True)
            daily.replace(partial)
            print("PARTIEL CARTE SEULEMENT", day, flush=True)
        else:
            daily.unlink(missing_ok=True)
        exhausted = (d.get("catalogue_products", 0) > 0
                     and d["catalogue_products"] == d.get("products"))
        # Retry failed downloads on a later pass. An exhausted catalogue needs
        # new data from the provider, so check it only once a week.
        hours = 168 if exhausted else 3
        retries[str(day)] = {"after": int(now.timestamp()) + 3600 * hours,
                             "reason": "catalogue" if exhausted else "download"}
        if exhausted:
            retries[str(day)].update(coverage=d.get("coverage_fraction"),
                                     max_gap_seconds=d.get("max_gap_seconds"))
        print(f"::warning::{day} incomplète. Nouvelle tentative au plus tôt dans {hours} h.")
    if retries or RETRIES.exists():
        RETRIES.parent.mkdir(parents=True, exist_ok=True)
        RETRIES.write_text(json.dumps(retries, sort_keys=True, indent=2) + "\n")


def collect(day):
    if day.year != 2026 or day not in missing(datetime.now(timezone.utc)):
        raise ValueError("Date hors périmètre ou déjà validée")
    print("COLLECTE", day, flush=True)
    try:
        subprocess.run([sys.executable, "foudre-li/archive_station.py", "--date", str(day),
                        "--workers", "6", "--budget-seconds", "900"], timeout=1080, check=True)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        print("Traitement interrompu ou couverture insuffisante", day, flush=True)
    record(day, datetime.now(timezone.utc))


if __name__ == "__main__":
    if sys.argv[1] == "plan":
        from parallax import Parallax, LUT
        Parallax(LUT)
        for day in plan(datetime.now(timezone.utc), int(os.environ["BACKLOG"])):
            print(day)
    elif sys.argv[1] == "collect":
        collect(date.fromisoformat(sys.argv[2]))
    elif sys.argv[1] == "summary":
        remaining = missing(datetime.now(timezone.utc))
        partial = sum(usable(product("partial", d)) for d in remaining)
        print("### Archives foudre 2026")
        print(f"\n{len(remaining) - partial} jours absents des cartes et {partial} jours partiels.")
        for arg in sys.argv[2:]:
            day = date.fromisoformat(arg)
            state = "validée" if complete(day) else "partielle sur la carte" if usable(product("partial", day)) else "à reprendre"
            print(f"\n- {day} — {state}")
    else:
        raise ValueError("Commande inconnue")
