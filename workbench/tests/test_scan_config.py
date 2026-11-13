"""检查待办 owns its switch and scope; settings keep only global model and reminder rules."""
import datetime as dt
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from store import Store, TZ
from reminder_core.repository import TaskRepository
from app.application import Application

STAMP = dt.datetime(2026, 10, 29, 12, tzinfo=TZ)
ROOT = Path(__file__).resolve().parents[1]


class ScanConfigTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'test.sqlite3'
        self.store = Store(self.path)
        self.repo = TaskRepository(self.store)
        self.repo.seed_scan_schedule(STAMP)
        self.app = types.SimpleNamespace(store=self.store, repository=self.repo,
                                         SCAN_FIELDS=Application.SCAN_FIELDS)

    def configure(self, body):
        return Application.configure_scan(self.app, body)

    def schedule(self):
        return self.repo.rows('task_schedules')[0]

    def test_legacy_switch_folds_into_the_schedule(self):
        with self.store.connect() as db:
            db.execute("INSERT INTO settings VALUES ('enabled','false','x')")
        TaskRepository(self.store)
        self.assertEqual(self.schedule()['enabled'], 0)
        self.assertEqual(self.schedule()['title'], '检查待办')
        with self.store.connect() as db:
            self.assertIsNone(db.execute("SELECT 1 FROM settings WHERE key='enabled'").fetchone())
        self.assertFalse(self.store.settings()['enabled'])

    def test_enabled_legacy_switch_keeps_schedule_on(self):
        with self.store.connect() as db:
            db.execute("INSERT INTO settings VALUES ('enabled','true','x')")
        TaskRepository(self.store)
        self.assertEqual(self.schedule()['enabled'], 1)
        self.assertTrue(self.store.settings()['enabled'])

    def test_one_switch_and_reenable_moves_next_run_forward(self):
        with self.store.connect() as db:
            db.execute("UPDATE task_schedules SET next_at='2020-01-01T03:00:00+08:00'")
        self.store.save_settings({'enabled': False})
        self.assertEqual(self.schedule()['enabled'], 0)
        self.assertFalse(self.store.settings()['enabled'])
        self.store.save_settings({'enabled': True})
        self.assertEqual(self.schedule()['enabled'], 1)
        # Re-enabling must not fire immediately because of a stale next_at.
        self.assertGreater(dt.datetime.fromisoformat(self.schedule()['next_at']), dt.datetime.now(TZ))
        with self.store.connect() as db:
            self.assertIsNone(db.execute("SELECT 1 FROM settings WHERE key='enabled'").fetchone())

    def test_configure_saves_switch_times_and_scope_together(self):
        result = self.configure({'id': 'nightly-scan', 'enabled': False, 'times': '08:30, 19:00',
                                 'lookback_hours': 24, 'horizon_hours': 96, 'max_per_run': 4})
        self.assertEqual(result, {'enabled': False, 'max_per_run': 4, 'lookback_hours': 24,
                                  'mail_lookback_days': 3, 'horizon_hours': 96})
        self.assertEqual(json.loads(self.schedule()['daily_times']), ['08:30', '19:00'])
        self.assertEqual(self.schedule()['enabled'], 0)
        self.assertEqual(self.store.settings()['lookback_hours'], 24)

    def test_invalid_request_changes_nothing(self):
        before = (self.store.settings(), self.schedule())
        for body in ({'id': 'nightly-scan', 'times': '25:00', 'lookback_hours': 12},
                     {'id': 'nightly-scan', 'lookback_hours': 0},
                     {'id': 'nightly-scan', 'model': 'x'},
                     {'id': 'other', 'enabled': True}):
            with self.assertRaises(ValueError):
                self.configure(body)
        self.assertEqual((self.store.settings(), self.schedule()), before)

    def test_settings_page_no_longer_owns_scan_fields(self):
        html = (ROOT / 'static' / 'index.html').read_text(encoding='utf-8')
        form = html[html.index('<form id="settings-form"'):html.index('</form>', html.index('<form id="settings-form"'))]
        for name in ('enabled', 'lookback_hours', 'horizon_hours', 'max_per_run'):
            self.assertNotIn('name="%s"' % name, form)
        for name in ('model', 'budget_usd', 'notify_start_hour', 'daily_limit', 'min_lead_minutes'):
            self.assertIn('name="%s"' % name, form)
        # Settings only points to 检查待办's own page.
        self.assertIn('data-go="inspection"', form)


if __name__ == '__main__':
    unittest.main()
