"""Inspect LI product time intervals only. This never publishes observations."""
import json
import os
import sys
import time
from calendar import monthrange
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from collect import COLLECTION, PRODUCT_TIME

PARIS = ZoneInfo("Europe/Paris")
UTC = timezone.utc
REPORT = Path("data/eumetsat-li/catalogue-2026.json")


def bounds(day):
    def utc(d):
        return datetime.combine(d, datetime.min.time(), PARIS).astimezone(UTC)
    return utc(day), utc(day + timedelta(days=1))


def gaps(day, spans):
    start, stop = bounds(day)
    cursor = start
    holes = []
    for left, right in sorted(spans):
        left, right = max(left, start), min(right, stop)
        if right <= left:
            continue
        if left > cursor:
            holes.append((cursor, left))
        cursor = max(cursor, right)
    if stop > cursor:
        holes.append((cursor, stop))
    lengths = [int((b - a).total_seconds()) for a, b in holes]
    fraction = 1 - sum(lengths) / (stop - start).total_seconds()
    largest = max(lengths, default=0)
    if fraction >= .995 and largest <= 30:
        return None
    return {"coverage_fraction": round(fraction, 6), "max_gap_seconds": largest,
            "map_eligible": fraction >= .99 and largest <= 900,
            "gaps_utc": [[a.strftime("%Y-%m-%dT%H:%M:%SZ"), n]
                         for (a, _), n in zip(holes, lengths)]}


def inspect_month(month, collection):
    # Include released days of the current month; never inspect a day before
    # the existing two-hour provider availability delay has elapsed.
    cutoff = datetime.now(UTC) - timedelta(hours=2)
    dates = [day for d in range(1, monthrange(2026, month)[1] + 1)
             if bounds(day := date(2026, month, d))[1] <= cutoff]
    if not dates:
        return
    findings = {}
    seen = set()
    for i in range(0, len(dates), 6):
        group = dates[i:i+6]
        start, stop = bounds(group[0])[0], bounds(group[-1])[1]
        for attempt in range(3):
            try:
                products = collection.search(
                    dtstart=(start - timedelta(minutes=15)).replace(tzinfo=None),
                    dtend=(stop + timedelta(minutes=15)).replace(tzinfo=None))
                names = {str(item) for item in products}
                if not names or len(names) != len(products):
                    raise ValueError("Incomplete search response")
                intervals = []
                for name in names:
                    m = PRODUCT_TIME.search(name)
                    if not m:
                        raise ValueError("Unrecognised LFL product")
                    a, b = [datetime.strptime(t, "%Y%m%d%H%M%S").replace(tzinfo=UTC)
                            for t in m.groups()]
                    if b <= a:
                        raise ValueError("Invalid timestamps")
                    intervals.append((a, b))
                break
            except Exception:
                if attempt == 2:
                    raise
                time.sleep(3 * (attempt + 1))
        seen.update(names)
        for day in group:
            data = gaps(day, intervals)
            if data is not None:
                findings[str(day)] = data
    info = {"schema": 1, "source": COLLECTION, "timezone": "Europe/Paris",
            "scope": "Catalogue only, before download and validation", "months": {}}
    if REPORT.exists():
        info = json.loads(REPORT.read_text())
        if info.get("source") != COLLECTION or info.get("schema") != 1:
            raise ValueError("Unexpected report")
    info["months"][str(dates[0])[:7]] = {
        "checked_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "days": len(dates), "potentially_complete": len(dates)-len(findings),
        "products_including_margins": len(seen), "gaps": findings}
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    tmp = REPORT.with_suffix(".tmp")
    tmp.write_text(json.dumps(info, indent=2, sort_keys=True) + "\n")
    tmp.replace(REPORT)
    print(f"{month:02d}/2026 — catalogue compatible avec {len(dates)-len(findings)} journées complètes sur {len(dates)}")


if __name__ == "__main__":
    try:
        import eumdac
        token = eumdac.AccessToken((os.environ["EUMETSAT_CONSUMER_KEY"],
                                    os.environ["EUMETSAT_CONSUMER_SECRET"]))
        inspect_month(int(sys.argv[1]), eumdac.DataStore(token).get_collection(COLLECTION))
    except Exception as exc:
        print("Échec du contrôle", type(exc).__name__)
        sys.exit(1)
