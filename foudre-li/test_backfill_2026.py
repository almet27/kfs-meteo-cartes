"""Offline regression checks for KFS lightning catch-up."""
import io
import json
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import backfill_2026 as bf
import archive_station as station
from incomplete_2026 import add_outages, station_hashes, recovered
from catalogue_2026 import bounds


class BackfillTest(unittest.TestCase):
    now = datetime(2026, 12, 12, 22, tzinfo=timezone.utc)

    def setUp(self):
        output = patch('sys.stdout', new=io.StringIO())
        output.start()
        self.addCleanup(output.stop)
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        root = Path(work.name)
        config = patch.multiple(bf, ROOT=root, RETRIES=root / "progress" / "retry-2026.json")
        config.start()
        self.addCleanup(config.stop)

    def put(self, folder, day, **fields):
        path = bf.ROOT / folder / f"{day}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        data = dict(schema=1, date=str(day), parallax=bf.METHOD, radius_km=15,
                    pilot=False, **fields)
        path.write_text(json.dumps(data))
        return path

    def mark(self, day):
        self.put("daily", day, complete=True, coverage_fraction=1, max_gap_seconds=0)

    def test_closest_month_first_including_its_repair(self):
        for i in range(23, 31):
            if i != 27:
                self.mark(date(2026, 11, i))
        self.put("partial", date(2026, 11, 27), complete=False, coverage_fraction=.993,
                 max_gap_seconds=600)
        for i in range(1, 6):
            self.mark(date(2026, 6, i))
        chosen = bf.plan(self.now, 93)
        self.assertEqual(len(set(chosen)), 94)
        self.assertEqual(chosen[:2], [date(2026, 11, 27), date(2026, 12, 11)])
        self.assertEqual(chosen[2:24], [date(2026, 11, i) for i in range(1, 23)])
        self.assertEqual(chosen[24:49], [date(2026, 6, i) for i in range(6, 31)])
        self.assertEqual(bf.plan(self.now, 0), [date(2026, 12, 11)])
        with self.assertRaises(ValueError):
            bf.plan(self.now, 94)

    def test_full_month_and_deferred_days_are_skipped(self):
        for i in range(1, 31):
            self.mark(date(2026, 11, i))
        for i in range(1, 28):
            self.mark(date(2026, 2, i))
        stuck = date(2026, 2, 28)
        self.put("daily", stuck, complete=False, coverage_fraction=.98, max_gap_seconds=1200,
                 products=143, catalogue_products=143)
        bf.record(stuck, self.now)
        planned = bf.plan(self.now, 93)
        self.assertNotIn(stuck, planned)
        self.assertFalse(any(d.month == 11 for d in planned))
        self.assertIn(stuck, bf.plan(self.now + timedelta(days=8), 93))

    def test_calendar_prioritises_whole_months_without_skipping_gaps(self):
        reachable = {"2026-04-03": {"map_eligible": True}}
        limited = {"2026-02-01": {"map_eligible": False}}
        months = {
            "2026-02": dict(days=28, potentially_complete=27, gaps=limited),
            "2026-04": dict(days=30, potentially_complete=29, gaps=reachable),
            "2026-08": dict(days=31, potentially_complete=31, gaps={})}
        report = bf.ROOT / "catalogue-2026.json"
        report.write_text(json.dumps(dict(schema=1, source=bf.COLLECTION,
            timezone="Europe/Paris", months=months)))
        ready = bf.plan(self.now, 93)
        self.assertEqual(ready[1:32], [date(2026, 8, i) for i in range(1, 32)])
        self.assertEqual(ready[32:62], [date(2026, 4, i) for i in range(1, 31)])
        self.assertEqual(ready[62].month, 6)
        report.write_text("{}")
        self.assertEqual(bf.plan(self.now, 1)[1], date(2026, 2, 1))

    def test_outage_observations_are_separate_and_require_station_signature(self):
        day = date(2026, 11, 6)
        start, stop = bounds(day)
        entries = [("2026-11-05", (["A", "B"], {}))]
        coords = {"A": ["A", 2, 49], "B": ["B", 3, 47]}
        hashes = station_hashes(entries, coords)
        state = dict(reason="catalogue", coverage=.5, max_gap_seconds=43200)
        self.put("progress", day, start_utc=start.isoformat(), end_utc=stop.isoformat(),
                 stations_sha256=next(iter(hashes)), hits=[0, 9],
                 products=["MTI1+LI-2-LFL--FD_OPE_20261105230000_20261106110000_N"])
        self.assertIsNone(recovered(day, state, {}))
        self.assertIsNone(recovered(day, dict(state, reason="download"), hashes))
        self.assertIsNone(recovered(day, dict(state, coverage=.98), hashes))
        self.assertEqual(recovered(day, state, hashes)["stations_with_flashes"], {"B": 9})
        bf.RETRIES.write_text(json.dumps({str(day): state}))
        periods = {"11": {"dates": ["2026-11-05"], "rows": [], "partial_dates": {}}, "annee": {}}
        add_outages(periods, entries, coords, bf.RETRIES)
        self.assertEqual(periods["11"].pop("excluded_dates")[str(day)]["max_gap_seconds"], 43200)
        self.assertEqual(periods["11"], {"dates": ["2026-11-05"], "rows": [], "partial_dates": {}})
        self.assertEqual(periods["annee"], {})
        entries.append((str(day), (["A", "B"], {})))
        add_outages(periods, entries, coords, bf.RETRIES)
        self.assertNotIn("excluded_dates", periods["11"])

    def test_no_checkpoint_cannot_block_new_dates(self):
        first = bf.plan(self.now, 3)
        lost = set(first[-2:])
        for day in lost:
            bf.record(day, self.now)
        second = bf.plan(self.now + timedelta(hours=4), 3)
        self.assertEqual(len(set(second)), 4)
        self.assertTrue(lost.isdisjoint(second))
        self.assertTrue(lost.issubset(bf.plan(self.now + timedelta(hours=4), 31)))

    def test_change_of_year_and_calendar_lengths(self):
        later = datetime(2027, 1, 10, tzinfo=timezone.utc)
        self.assertEqual(bf.plan(later, 28), [date(2026, 2, d) for d in range(1, 29)])
        for i in range(1, 31):
            self.mark(date(2026, 12, i))
        self.assertEqual(bf.plan(later, 1), [date(2026, 12, 31)])

    def test_partial_is_not_complete_and_stays_until_improved(self):
        day = date(2026, 5, 1)
        old = self.put("partial", day, complete=False, coverage_fraction=.994, max_gap_seconds=490)
        self.put("daily", day, complete=False, coverage_fraction=.98, max_gap_seconds=1200,
                 products=143, catalogue_products=143)
        bf.record(day, self.now)
        self.assertFalse(bf.complete(day))
        self.assertEqual(bf.read(old)["coverage_fraction"], .994)
        self.assertEqual(bf.read(bf.RETRIES)[str(day)]["after"], self.now.timestamp() + 7 * 86400)
        self.assertNotIn(day, bf.plan(self.now, 3))
        self.put("daily", day, complete=True, coverage_fraction=1, max_gap_seconds=0)
        bf.record(day, self.now)
        self.assertTrue(bf.complete(day))
        self.assertFalse(old.exists())
        self.assertNotIn(str(day), bf.read(bf.RETRIES))
        self.assertNotIn(day, bf.missing(self.now))

    def test_new_partial_does_not_enter_station_counts(self):
        day = date(2026, 12, 11)
        self.put("daily", day, complete=False, coverage_fraction=.993, max_gap_seconds=600,
                 products=144, catalogue_products=145)
        bf.record(day, self.now)
        self.assertTrue(bf.usable(bf.product("partial", day)))
        self.assertIn(day, bf.missing(self.now))
        self.assertNotIn(day, bf.plan(self.now, 3))
        self.assertEqual(bf.read(bf.RETRIES)[str(day)]["after"], self.now.timestamp() + 10800)

    def test_local_day_and_availability_delay(self):
        first = datetime(2026, 1, 2, 1, tzinfo=timezone.utc)
        self.assertEqual(bf.missing(first - timedelta(seconds=1)), [])
        self.assertEqual(bf.missing(first), [date(2026, 1, 1)])
        self.assertEqual(len(bf.missing(self.now)), 345)
        self.assertEqual(bf.missing(datetime(2027, 1, 3, tzinfo=timezone.utc))[-1], date(2026, 12, 31))

    def test_retry_only_failed_products_and_remap_positions(self):
        attempts = [[(2, [], "timeout"), (1, [1], None), (0, [], "timeout")],
                    [(1, [0], None), (0, [2], None)]]
        with patch.object(station, "archive_results", side_effect=attempts) as results, \
                patch.object(station.time, "sleep"):
            got = list(station.archive_with_retry(["a", "b", "c"], 2, float("inf")))
        self.assertEqual(results.call_args.args[0], ["c", "a"])
        self.assertEqual(sorted(got), [(i, [i], None) for i in range(3)])

    def test_last_attempt_is_serial_and_yields_each_file_once(self):
        attempts = [[(0, [], None), (1, None, "timeout")],
                    [(0, None, "timeout")], [(0, [1], None)]]
        with patch.object(station, "archive_results", side_effect=attempts) as results, \
                patch.object(station.time, "sleep"):
            got = list(station.archive_with_retry(["a", "b"], 6, float("inf")))
        self.assertEqual(got, [(0, [], None), (1, [1], None)])
        self.assertEqual([x.args[1] for x in results.call_args_list], [6, 2, 1])

    def test_no_retry_after_deadline(self):
        with patch.object(station, "archive_results", return_value=[(0, None, "timeout")]) as results:
            got = list(station.archive_with_retry(["a"], 2, 0))
        self.assertEqual(results.call_count, 1)
        self.assertEqual(got, [(0, None, "timeout")])


if __name__ == "__main__":
    unittest.main()
