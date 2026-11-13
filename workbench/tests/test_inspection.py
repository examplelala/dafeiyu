"""检查待办 health: failure streaks, per-source reads and readable summaries."""
import datetime as dt
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from store import Store, TZ
from reminder_core import inspection
from reminder_core.repository import TaskRepository
from reminder_core.views import task_views

STAMP = dt.datetime(2026, 11, 13, 21, tzinfo=TZ)
OK = {'ok': True}


class InspectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / 'test.sqlite3')
        self.repo = TaskRepository(self.store)
        self.repo.seed_scan_schedule(STAMP)

    def run_row(self, hour, status, mode='APPLY', sources=None, result=None, error=''):
        started = STAMP.replace(hour=hour).isoformat(timespec='seconds')
        with self.store.connect() as db:
            db.execute("INSERT INTO runs(id,mode,status,started_at,finished_at,settings,sources,result,error) "
                       "VALUES(?,?,?,?,?,'{}',?,?,?)",
                       ('run-%02d' % hour, mode, status, started, started, json.dumps(sources or {}),
                        json.dumps(result or {}), error))

    def test_consecutive_routine_failures_are_one_issue_and_previews_do_not_count(self):
        self.run_row(9, 'completed', sources={'tasks': OK, 'mail_primary': OK}, result={'created': [{}]})
        self.run_row(14, 'failed', error='timed out')
        self.run_row(16, 'failed', mode='DRY_RUN', error='timed out')
        self.run_row(20, 'failed', error='timed out')
        health = inspection.status(self.store, STAMP)
        self.assertEqual(health['failure_streak'], 2)
        self.assertEqual(health['last_success']['id'], 'run-09')
        self.assertEqual([i['kind'] for i in health['issues']], ['failure'])
        self.assertEqual(health['issues'][0]['since'], STAMP.replace(hour=14).isoformat(timespec='seconds'))
        # Sources come from the last completed check, which actually reached the mailbox.
        self.assertEqual([s['key'] for s in health['sources']], ['tasks', 'mail_primary'])

    def test_failed_source_in_a_completed_check_is_reported(self):
        self.run_row(14, 'partial', sources={'tasks': OK, 'mail_secondary': {'ok': False, 'error': 'login'}})
        health = inspection.status(self.store, STAMP)
        self.assertEqual(health['failure_streak'], 0)
        self.assertEqual(health['issues'][0]['kind'], 'sources')
        self.assertIn('备用邮箱', health['issues'][0]['title'])

    def test_summary_and_title_replace_raw_results(self):
        self.assertEqual(inspection.result_summary({'created': [{}, {}], 'state_updates': [{}], 'candidates': []}),
                         '新增 2 条提醒 · 记录 1 条事项进展')
        self.assertEqual(inspection.result_summary({'created': [], 'candidates': []}), '没有需要新安排的提醒')
        self.assertEqual(inspection.display_title({'action': 'scan', 'title': '每日开放事项检查', 'params': '{"apply": false}'}),
                         '检查待办（预览）')

    def test_task_list_can_leave_out_inspection(self):
        ids = [d['id'] for d in task_views(self.store)['definitions']]
        self.assertIn(inspection.DEFINITION_ID, ids)
        ids = [d['id'] for d in task_views(self.store, include_inspection=False)['definitions']]
        self.assertNotIn(inspection.DEFINITION_ID, ids)


if __name__ == '__main__':
    unittest.main()
