import datetime as dt
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from store import Store, TZ
from reminder_core.repository import TaskRepository
from reminder_core.task_service import TaskService
from reminder_core.manual_trigger import trigger_definition, TriggerConflict
from reminder_core.views import task_views, execution_view
from reminder_core.contracts import ExecutionResult
from test_unified_views import TestUnifiedHTTP

STAMP = dt.datetime(2026, 10, 29, 12, tzinfo=TZ)


class ManualTriggerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name)/'test.sqlite3')
        self.repo = TaskRepository(self.store)
        self.service = TaskService(self.repo, lambda: STAMP)
        self.repo.seed_scan_schedule(STAMP)

    def trigger(self, key='one', preview=False, definition='schedule:nightly-scan'):
        return trigger_definition(self.repo, definition, key, preview, STAMP)

    def test_cycle_keeps_schedule_and_groups_manual_execution(self):
        before = self.repo.rows('task_schedules')
        task = self.trigger()
        self.assertEqual(before, self.repo.rows('task_schedules'))
        self.assertEqual(task['status'], 'ready')
        self.assertTrue(task['params']['apply'])
        self.assertEqual(self.trigger()['id'], task['id'])
        with self.assertRaises(TriggerConflict): self.trigger('double-click')
        claimed = self.repo.claim(STAMP)
        self.repo.finish(claimed, ExecutionResult(True), 'completed', stamp=STAMP)
        view = task_views(self.store)
        self.assertEqual(len(view['definitions']), 1)
        self.assertEqual(view['definitions'][0]['run_count'], 1)
        self.assertEqual(view['executions'][0]['definition_id'], 'schedule:nightly-scan')
        detail = execution_view(self.store, claimed['run_id'])
        self.assertTrue(detail['manual'])
        self.assertEqual(detail['definition_id'], 'schedule:nightly-scan')
        self.assertNotEqual(self.trigger('again')['id'], task['id'])

    def test_preview_and_disabled_are_respected(self):
        task = self.trigger(preview=True)
        self.assertFalse(task['params']['apply'])
        with self.assertRaises(ValueError): self.trigger(preview=False)
        self.store.save_settings({'enabled':False})
        with self.assertRaises(ValueError): self.trigger('disabled')
        self.assertFalse(task_views(self.store)['definitions'][0]['can_trigger'])

    def test_pending_single_task_is_moved_forward_without_duplicate_send(self):
        task = self.service.create({'title':'通知','action':'notify','text':'通知原文',
                                    'execute_at':(STAMP+dt.timedelta(hours=2)).isoformat()})
        before = len(self.repo.rows('work_tasks'))
        result = self.trigger(definition='task:'+task['id'])
        self.assertEqual(result['id'], task['id'])
        self.assertEqual(result['execute_at'], STAMP.isoformat())
        self.assertEqual(before, len(self.repo.rows('work_tasks')))
        self.assertEqual(self.repo.dispatch_due(STAMP+dt.timedelta(hours=3)),0)
        claimed = self.repo.claim(STAMP)
        self.repo.finish(claimed, ExecutionResult(True), 'completed', stamp=STAMP)
        again = self.trigger('again', definition='task:'+task['id'])
        self.assertNotEqual(again['id'], task['id'])
        self.assertEqual(len(task_views(self.store)['definitions']),2)  # cycle + original single
        self.assertTrue(next(d for d in task_views(self.store)['definitions'] if d['kind']=='once')['active_task_id'])

    def test_cancelled_and_invalid_preview_reject(self):
        task = self.service.create({'title':'通知','action':'notify','text':'内容'})
        with self.assertRaises(ValueError): self.trigger(preview=True,definition='task:'+task['id'])
        self.service.cancel(task['id'])
        with self.assertRaises(ValueError): self.trigger(definition='task:'+task['id'])
        with self.assertRaises(ValueError): self.trigger(definition='schedule:missing')
        with self.assertRaises(ValueError): self.trigger(key='')

    def test_double_submit_is_atomic(self):
        outcomes=[]
        def run(key):
            try: outcomes.append(self.trigger(key)['id'])
            except TriggerConflict: outcomes.append('conflict')
        threads=[threading.Thread(target=run,args=(str(i),)) for i in range(2)]
        for t in threads:t.start()
        for t in threads:t.join()
        self.assertEqual(outcomes.count('conflict'),1)
        self.assertEqual(len(self.repo.rows('work_tasks')),1)

    def test_due_automatic_scan_cannot_be_duplicated_manually(self):
        with self.store.connect() as db:
            db.execute('UPDATE task_schedules SET next_at=?', ((STAMP-dt.timedelta(days=1)).isoformat(),))
        self.repo.materialize_schedules(STAMP)
        with self.assertRaises(TriggerConflict): self.trigger()
        self.assertEqual(len(self.repo.rows('work_tasks')),1)

    def test_purpose_uses_current_settings_and_sources(self):
        self.store.save_settings({'lookback_hours':24,'horizon_hours':48})
        definition=task_views(self.store)['definitions'][0]
        self.assertIn('24 小时',definition['description'])
        self.assertIn('48 小时',definition['description'])
        self.assertIn('Codex',definition['source_description'])


class ManualTriggerHTTPTests(TestUnifiedHTTP):
    def test_trigger_auth_validation_conflict_and_no_external_execution(self):
        body={'definition_id':'schedule:nightly-scan','request_key':'http','preview':True}
        endpoint='/api/definitions/trigger'
        self.assertEqual(self.request('POST',endpoint,body)[0],401)
        self.server.allow_local=True
        self.assertEqual(self.request('POST',endpoint,body)[0],403)
        self.assertEqual(self.request('POST',endpoint,body,self.headers|{'Origin':'https://bad.example'})[0],403)
        with patch.dict('os.environ',{'REMINDER_ALLOW_LINUX_RUN':'1'}), patch('app.routes.kick_worker',return_value=123) as kick:
            self.assertEqual(self.request('POST',endpoint,body|{'extra':True},self.headers)[0],400)
            code,result=self.request('POST',endpoint,body,self.headers)
            self.assertEqual(code,202)
            self.assertFalse(result['task']['params']['apply'])
            self.assertEqual(self.request('POST',endpoint,body,self.headers)[1]['task']['id'],result['task']['id'])
            self.assertEqual(self.request('POST',endpoint,body|{'request_key':'other'},self.headers)[0],409)
            self.assertEqual(len(self.server.repository.rows('work_runs')),0)
            self.assertTrue(kick.called)


if __name__=='__main__': unittest.main()
