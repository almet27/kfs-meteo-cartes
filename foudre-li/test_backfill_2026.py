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

    def test_queue_cannot_be_blocked_by_exhausted_days(self):
        for i in range(1, 16):
            self.put("progress", date(2026, 2, i), products=list(range(144)))
        repair = date(2026, 12, 8)
        self.put("partial", repair, complete=False, coverage_fraction=.993,
                 max_gap_seconds=600, catalogue_coverage_fraction=1, catalogue_max_gap_seconds=0)
        chosen = bf.plan(self.now, 3)
        self.assertEqual(len(set(chosen)), 4)
        self.assertEqual(chosen[0], repair)
        self.assertIn(date(2026, 12, 11), chosen)
        self.assertEqual(sum(4 <= d.month <= 9 for d in chosen), 2)
        self.assertEqual(len(bf.plan(self.now, 0)), 1)
        with self.assertRaises(ValueError):
            bf.plan(self.now, 4)

    def test_no_checkpoint_cannot_block_new_dates(self):
        first = bf.plan(self.now, 3)
        lost = set(first[-2:])
        for day in lost:
            bf.record(day, self.now)
        second = bf.plan(self.now + timedelta(hours=4), 3)
        self.assertEqual(len(set(second)), 4)
        self.assertEqual(len(lost.intersection(second)), 1)
        self.assertTrue(lost.isdisjoint(second[-2:]))
        bf.record(second[0], self.now + timedelta(hours=4))
        third = bf.plan(self.now + timedelta(hours=8), 3)
        self.assertEqual(lost, {second[0], third[0]})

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

    def test_no_retry_after_deadline(self):
        with patch.object(station, "archive_results", return_value=[(0, None, "timeout")]) as results:
            got = list(station.archive_with_retry(["a"], 2, 0))
        self.assertEqual(results.call_count, 1)
        self.assertEqual(got, [(0, None, "timeout")])


if __name__ == "__main__":
    unittest.main()
