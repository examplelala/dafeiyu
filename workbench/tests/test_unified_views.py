import datetime as dt
import http.client
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from store import Store, TZ, execution_lock
from progress import record_progress
from reminder_core.repository import TaskRepository
from reminder_core.task_service import TaskService
from reminder_core.views import item_views, task_views, execution_view
from serve import Console
from runtime import kick_progress_sync

STAMP = dt.datetime(2026, 10, 28, 15, tzinfo=TZ)


class TestUnifiedViews(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / 'data.sqlite3')
        self.repo = TaskRepository(self.store)
        self.service = TaskService(self.repo, lambda: STAMP)
        self.store.upsert_item({'item_id':'one','title':'联系导师','why_now':'重要','source':'用户','deadline':None,'notify_at':None})

    def create(self, **kwargs):
        return self.service.create({'title':'检查公告','action':'notify','text':'检查公告',**kwargs})

    def add_run(self, task_id, run_id, stamp=STAMP):
        with self.store.connect() as db:
            db.execute("INSERT INTO work_runs(id,task_id,claim_token,status,started_at,finished_at,result,raw_output) VALUES(?,?,?,'completed',?,?,?,?)",(run_id,task_id,'claim',stamp.isoformat(),(stamp+dt.timedelta(seconds=12)).isoformat(),json.dumps({'summary':'本次检查完成'}),'private model output'))

    def test_one_schedule_has_many_executions_and_one_offs_stay_distinct(self):
        self.repo.seed_scan_schedule(STAMP-dt.timedelta(days=3))
        for day in range(3):
            self.repo.materialize_schedules(STAMP-dt.timedelta(days=2-day))
        scheduled = self.repo.rows('work_tasks')
        self.assertEqual(len(scheduled),3)
        for i,t in enumerate(scheduled):
            self.add_run(t['id'],'run-'+str(i),STAMP-dt.timedelta(days=i))
        self.create(); self.create()
        view = task_views(self.store,limit=1)
        self.assertEqual(len(view['definitions']),3)
        cycle = next(d for d in view['definitions'] if d['kind']=='schedule')
        self.assertEqual(cycle['run_count'],3)
        self.assertNotIn('result',cycle['last_run'])
        self.assertEqual(view['execution_count'],3)
        self.assertEqual(len(view['executions']),1)
        self.assertEqual(len(task_views(self.store,limit=None)['executions']),3)
        detail = execution_view(self.store,'run-2')
        self.assertEqual(detail['definition_id'],'schedule:nightly-scan')
        self.assertEqual(detail['result']['summary'],'本次检查完成')
        self.assertNotIn('raw_output',detail)
        self.assertIsNone(execution_view(self.store,'missing'))
        self.store.save_settings({'enabled':False})
        cycle=next(d for d in task_views(self.store)['definitions'] if d['kind']=='schedule')
        self.assertFalse(cycle['enabled']); self.assertIsNone(cycle['next_at'])

    def test_complete_hides_next_reminder_keeps_history_and_undo_does_not_recreate(self):
        future=(STAMP+dt.timedelta(days=1)).isoformat()
        with self.store.connect() as db:
            db.execute("INSERT INTO reminders(id,item_id,idempotency_key,title,description,notify_at,created_at,updated_at,status,resource_type,resource_id) VALUES('notice','one','stable','联系导师','one',?,?,?,'scheduled','calendar','event_0')",(future,STAMP.isoformat(),STAMP.isoformat()))
        task=self.create(item_id='one')
        self.assertEqual(item_views(self.store,STAMP)[0]['next_reminder_at'],future)
        payload={'item_id':'one','action':'complete','request_key':'done','observed_at':STAMP.isoformat(),'evidence':'用户点击完成','source':'web'}
        record_progress(self.store,payload,True,'web',STAMP)
        item=item_views(self.store,STAMP)[0]
        self.assertTrue(item['is_completed']); self.assertIsNone(item['next_reminder_at'])
        self.assertEqual(item['reminder_count'],1)
        self.assertTrue(item['reminder_sync_pending'])
        self.assertEqual(self.repo.get(task['id'])['status'],'cancelled')
        record_progress(self.store,{**payload,'action':'reopen','request_key':'undo','observed_at':(STAMP+dt.timedelta(seconds=1)).isoformat()},True,'web',STAMP+dt.timedelta(seconds=1))
        self.assertTrue(item_views(self.store,STAMP)[0]['is_following'])
        self.assertIsNone(item_views(self.store,STAMP)[0]['next_reminder_at'])
        self.assertEqual(len(self.store.list_rows('reminders')),1)
        self.assertEqual(self.repo.get(task['id'])['status'],'cancelled')

    def test_sync_launcher_only_due_pending_jobs_and_preserves_db(self):
        with patch('runtime.subprocess.Popen') as popen:
            self.assertIsNone(kick_progress_sync(self.store)); popen.assert_not_called()
        # Use the real progress writer to produce a durable cleanup job.
        future='2099-01-01T10:00:00+08:00'
        with self.store.connect() as db:
            db.execute("INSERT INTO reminders(id,item_id,idempotency_key,title,description,notify_at,created_at,updated_at,status,resource_type,resource_id) VALUES('n','one','key','事项','one',?,?,?,'scheduled','calendar','event_0')",(future,STAMP.isoformat(),STAMP.isoformat()))
        record_progress(self.store,{'item_id':'one','action':'complete','evidence':'完成','source':'web','observed_at':STAMP.isoformat()},True,'web',STAMP)
        with patch('runtime.subprocess.Popen') as popen:
            popen.return_value.pid=123
            self.assertEqual(kick_progress_sync(self.store),123)
            self.assertEqual(popen.call_args.kwargs['env']['REMINDER_DB'],str(self.store.path.resolve()))
            self.assertEqual(popen.call_args.args[0][-1],'retry')
        with self.store.connect() as db:
            db.execute("UPDATE reminder_jobs SET retry_at='2099-01-01T00:00:00+08:00'")
        with patch('runtime.subprocess.Popen') as popen:
            self.assertIsNone(kick_progress_sync(self.store)); popen.assert_not_called()
        with self.store.connect() as db:
            db.execute("UPDATE reminder_jobs SET status='blocked',retry_at=NULL")
        with patch('runtime.subprocess.Popen') as popen:
            self.assertIsNone(kick_progress_sync(self.store)); popen.assert_not_called()


class TestUnifiedHTTP(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.server=Console(('127.0.0.1',0),Path(self.temp.name)/'data.sqlite3','test-password-123456')
        self.server.repository.seed_scan_schedule()
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True); self.thread.start()
        self.addCleanup(self.close)
        self.server.store.upsert_item({'item_id':'one','title':'联系导师','why_now':'重要','source':'用户','deadline':None,'notify_at':None})
        self.headers={'X-Reminder-Token':self.server.token}

    def close(self):
        self.server.shutdown(); self.server.server_close(); self.thread.join(); self.temp.cleanup()

    def request(self,method,path,body=None,headers=None):
        conn=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=5)
        conn.request(method,path,json.dumps(body) if body is not None else None,headers or {})
        reply=conn.getresponse(); data=reply.read(); status=reply.status; conn.close()
        return status,json.loads(data)

    def test_completion_auth_validation_retry_and_reopen(self):
        body={'item_id':'one','action':'complete','request_key':'stable','observed_at':dt.datetime.now(TZ).isoformat()}
        self.assertEqual(self.request('POST','/api/items/progress',body)[0],401)
        self.server.allow_local=True
        self.assertEqual(self.request('POST','/api/items/progress',body)[0],403)
        self.assertEqual(self.request('POST','/api/items/progress',body,self.headers|{'Origin':'https://untrusted.example'})[0],403)
        self.assertEqual(self.request('POST','/api/items/progress',body|{'action':'delete'},self.headers)[0],400)
        self.assertEqual(self.request('POST','/api/items/progress',body|{'item_id':'missing'},self.headers)[0],400)
        with patch('app.routes.kick_progress_sync',return_value=None):
            with execution_lock(Path(self.temp.name)):
                self.assertEqual(self.request('POST','/api/items/progress',body,self.headers)[0],409)
            code,data=self.request('POST','/api/items/progress',body,self.headers)
            self.assertEqual(code,200); self.assertTrue(data['item']['is_completed'])
            code,data=self.request('POST','/api/items/progress',body,self.headers)
            self.assertEqual(code,200); self.assertTrue(data['progress']['duplicate'])
            self.assertEqual(len(self.server.store.list_rows('progress_events')),1)
            code,data=self.request('POST','/api/items/progress',body|{'request_key':'undo','action':'reopen','observed_at':dt.datetime.now(TZ).isoformat()},self.headers)
            self.assertEqual(code,200); self.assertTrue(data['item']['is_following'])

    def test_execution_and_definition_api_are_separate_and_protected(self):
        self.assertEqual(self.request('GET','/api/definitions/schedule%3Anightly-scan')[0],401)
        self.assertEqual(self.request('GET','/api/executions/missing')[0],401)
        self.server.allow_local=True
        code,data=self.request('GET','/api/state')
        self.assertEqual(code,200); self.assertEqual(len(data['task_view']['definitions']),1)
        code,data=self.request('GET','/api/definitions/schedule%3Anightly-scan')
        self.assertEqual(code,200); self.assertEqual(data['executions'],[])
        self.assertEqual(self.request('GET','/api/definitions/task%3Amissing')[0],404)
        self.assertEqual(self.request('GET','/api/executions/missing')[0],404)
