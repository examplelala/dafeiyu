"""User-set check times: pure helpers plus materialisation."""
import datetime as dt
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from store import Store
from reminder_core.repository import TaskRepository
from reminder_core.schedules import latest_slot, next_slot, parse_times

TZ = dt.timezone(dt.timedelta(hours=8))
BASE = dt.datetime(2026, 10, 30, 2, 0, tzinfo=TZ)


class ParseTimesTests(unittest.TestCase):
    def test_accepts_common_separators(self):
        self.assertEqual(parse_times("12:00, 03:00"), ["03:00", "12:00"])
        self.assertEqual(parse_times("3:05 18:30"), ["03:05", "18:30"])
        self.assertEqual(parse_times(["09:00", "09:00"]), ["09:00"])

    def test_rejects_bad_values(self):
        for value in ("", "24:00", "12:60", "noon", ["%02d:00" % h for h in range(1, 10)]):
            with self.assertRaises(ValueError):
                parse_times(value)

    def test_slots(self):
        times = ["03:00", "12:00"]
        self.assertEqual(latest_slot(BASE, times), dt.datetime(2026, 10, 29, 12, 0, tzinfo=TZ))
        self.assertEqual(next_slot(BASE, times), dt.datetime(2026, 10, 30, 3, 0, tzinfo=TZ))
        noon = dt.datetime(2026, 10, 30, 12, 0, tzinfo=TZ)
        self.assertEqual(latest_slot(noon, times), noon)
        self.assertEqual(next_slot(noon, times), dt.datetime(2026, 10, 31, 3, 0, tzinfo=TZ))


class MaterialiseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / "data.sqlite3")
        self.repo = TaskRepository(self.store)
        self.repo.seed_scan_schedule(BASE)

    def tasks(self):
        with sqlite3.connect(self.store.path) as db:
            return db.execute("select request_key,execute_at from work_tasks order by created_at").fetchall()

    def test_two_slots_per_day(self):
        self.repo.update_schedule_times("nightly-scan", ["03:00", "12:00"], stamp=BASE)
        self.assertEqual(self.repo.materialize_schedules(BASE), 0)
        morning = dt.datetime(2026, 10, 30, 3, 0, 5, tzinfo=TZ)
        self.assertEqual(self.repo.materialize_schedules(morning), 1)
        self.assertEqual(self.repo.materialize_schedules(morning), 0)
        noon = dt.datetime(2026, 10, 30, 12, 0, 5, tzinfo=TZ)
        self.assertEqual(self.repo.materialize_schedules(noon), 1)
        self.assertEqual(len(self.tasks()), 2)

    def test_missed_slots_collapse_into_one(self):
        self.repo.update_schedule_times("nightly-scan", ["03:00", "12:00"], stamp=BASE)
        late = dt.datetime(2026, 10, 31, 13, 0, tzinfo=TZ)
        self.assertEqual(self.repo.materialize_schedules(late), 1)
        self.assertEqual(len(self.tasks()), 1)
        with sqlite3.connect(self.store.path) as db:
            next_at, daily_times = db.execute("select next_at,daily_times from task_schedules").fetchone()
        self.assertEqual(next_at[:19], "2026-11-01T03:00:00")
        self.assertIn("12:00", daily_times)

    def test_update_returns_next_run(self):
        result = self.repo.update_schedule_times("nightly-scan", "09:00, 21:00", stamp=BASE)
        self.assertEqual(result["times"], ["09:00", "21:00"])
        self.assertEqual(result["next_at"], "2026-10-30T09:00:00+08:00")

    def test_missing_schedule_is_recreated(self):
        with self.store.connect() as db:
            db.execute("DELETE FROM task_schedules")
        result = self.repo.update_schedule_times("nightly-scan", ["07:30"], stamp=BASE)
        self.assertEqual(result["times"], ["07:30"])
        self.assertEqual(result["next_at"], "2026-10-30T07:30:00+08:00")
        self.assertEqual(len(self.repo.rows("task_schedules")), 1)


if __name__ == "__main__":
    unittest.main()
