"""Plan and resume the KFS 2026 LI archive. Only archive_station decodes data."""
import json
import os
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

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
    if not 0 <= n <= 3:
        raise ValueError("backlog_days hors limites")
    retries = read(RETRIES)
    days = [d for d in missing(now) if retries.get(str(d), {}).get("after", 0) <= now.timestamp()]
    partial, counts = {}, {}
    for d in days:
        saved = product("progress", d).get("products", [])
        counts[d] = len(set(saved)) if isinstance(saved, list) and len(saved) <= 170 else 0
        data = product("partial", d)
        if usable(data):
            partial[d] = data
    # An empty catalogue or a failed search produces no checkpoint. It must
    # still move to the retry queue instead of taking up a new-day slot.
    attempted = {d for d in days if counts[d] or d in partial or str(d) in retries}
    fresh = [d for d in days if d not in attempted]
    recent = now.astimezone(PARIS).date() - timedelta(days=7)
    latest = next((d for d in reversed(fresh) if d >= recent), None)
    if not latest:
        latest = next((d for d in reversed(days) if d >= recent and d not in partial), None)
    # Spread the first passes across months, with storm season first each round.
    fresh = sorted((d for d in fresh if d != latest),
                   key=lambda d: (d.day, not 4 <= d.month <= 9, d.month))

    def resume_key(d):
        p = partial.get(d, {})
        recoverable = (p.get("catalogue_coverage_fraction", 0) >= .995
                       and p.get("catalogue_max_gap_seconds", 9999) <= 30)
        state = retries.get(str(d), {})
        # Oldest due date first so a corrupt product cannot starve the others.
        return (state.get("after", 0), not recoverable, -counts[d], -d.toordinal())

    resume = sorted(attempted - {latest}, key=resume_key)
    # A full checkpoint can still hide a permanent gap in the satellite catalogue.
    # Never let such days occupy every historical slot.
    new_count = min(len(fresh), max(1, n - 1)) if n else 0
    repairs = resume[:n - new_count]
    return repairs + ([latest] if latest else []) + fresh[:n - len(repairs)]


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
                        "--workers", "2", "--budget-seconds", "900"], timeout=1080, check=True)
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
