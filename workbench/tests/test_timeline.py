"""Timeline is a read-only projection across existing business records."""
import datetime as dt
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from store import Store, TZ
from reminder_core.repository import TaskRepository
from reminder_core.task_service import TaskService
from reminder_core.autocontinue import AutoContinue
from reminder_core.timeline import build

STAMP = dt.datetime(2026, 10, 31, 22, 0, tzinfo=TZ)


class TimelineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / 'data.sqlite3')
        self.repo = TaskRepository(self.store)
        self.tasks = TaskService(self.repo, lambda: STAMP)
        self.auto = AutoContinue(self.store)
        with self.store.connect() as db:
            for item_id, title, status, deadline in (
                ('job:open', '开放事项', 'open', '2026-11-01T09:00:00+08:00'),
                ('job:done', '已完成事项', 'completed', '2026-11-01T11:00:00+08:00'),
                ('job:past', '过去事项', 'open', '2026-10-31T10:00:00+08:00'),
            ):
                db.execute(
                    'INSERT INTO items(item_id,title,status,deadline,created_at,updated_at) '
                    'VALUES(?,?,?,?,?,?)',
                    (item_id, title, status, deadline, STAMP.isoformat(), STAMP.isoformat()))
            db.execute(
                'INSERT INTO reminders(id,item_id,idempotency_key,title,description,notify_at,'
                'created_at,updated_at,status) VALUES(?,?,?,?,?,?,?,?,?)',
                ('reminder-future', 'job:open', 'key-one', '开放事项提醒', 'item_id：job:open',
                 '2026-11-01T08:00:00+08:00', STAMP.isoformat(), STAMP.isoformat(), 'scheduled'))
            db.execute(
                'INSERT INTO task_schedules(id,title,action,params,next_at,daily_hour,enabled,daily_times) '
                "VALUES('nightly','每日检查','scan','{\"apply\":true}',?,3,1,'[\"03:00\"]')",
                ('2026-11-01T03:00:00+08:00',))
        self.tasks.create({
            'title': '定时通知', 'action': 'notify', 'text': '提醒内容',
            'execute_at': '2026-11-01T10:00:00+08:00', 'notify': True,
        })
        task = self.auto.create({
            'title': 'AI 任务', 'prompt': '继续执行', 'cwd': self.temp.name,
            'max_rounds': 3, 'interval_seconds': 5, 'budget_usd': 1,
        })
        with self.store.connect() as db:
            db.execute("UPDATE auto_tasks SET status='running',next_at=? WHERE id=?",
                       ('2026-11-01T12:00:00+08:00', task['id']))

    def test_timeline_merges_sources_and_skips_past_or_completed_items(self):
        result = build(self.store, days=30, stamp=STAMP)
        self.assertEqual(
            [event['kind'] for event in result['events']],
            ['schedule', 'item_reminder', 'item_deadline', 'work_task', 'auto_task'])
        self.assertEqual(result['events'][1]['link_kind'], 'item')
        self.assertEqual(result['events'][1]['link_id'], 'job:open')
        self.assertEqual(result['events'][3]['link_kind'], 'definition')
        self.assertEqual(result['events'][4]['link_kind'], 'auto')
        self.assertNotIn('job:done', {event.get('item_id') for event in result['events']})
        self.assertEqual(result['total'], 5)

    def test_window_and_limit_are_bounded(self):
        result = build(self.store, days=1, stamp=STAMP)
        self.assertTrue(all(event['at'] <= result['window_end'] for event in result['events']))
        limited = build(self.store, days=30, limit=2, stamp=STAMP)
        self.assertEqual(len(limited['events']), 2)
        self.assertTrue(limited['truncated'])
        for days in (0, 366, True):
            with self.assertRaises(ValueError):
                build(self.store, days=days, stamp=STAMP)


if __name__ == '__main__':
    unittest.main()
