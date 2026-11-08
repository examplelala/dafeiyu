"""Cross-layer acceptance: persisted facts, recovery, independent channels and real chat actions."""
import ast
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
from app.application import Application
from reminder_core.repository import TaskRepository
from reminder_core.task_service import TaskService
from reminder_core.worker import Worker
from reminder_core.autocontinue import AutoContinue
from reminder_core.execution.service import ExecutionService
from reminder_core.contracts import ExecutionResult, Receipt
from reminder_core.notifier import NotificationDispatcher, SendError
from reminder_core.communication import feedback_flow, migrate_notifications
from core.infrastructure.messaging_repository import communications, SqliteMessages
from core.infrastructure.runtime_repository import runtime
from core.infrastructure.runtime_repository import SqliteRunRepository
from core.communication import DeliveryService
from core.contracts import MessageIntent, DeliveryReceipt, InvocationContext


class ArchitectureTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.store = Store(self.base / 'data.sqlite3')
        self.time = dt.datetime.now(TZ)
        self.clock = lambda: self.time.isoformat(timespec='seconds')
        self.repo = TaskRepository(self.store)
        self.tasks = TaskService(self.repo, lambda: self.time)
        self.auto = AutoContinue(self.store)
        self.records = ExecutionService(self.store)
        self.app = Application(self.store, self.repo, self.tasks, self.auto, self.records)
        self.messages = communications(self.store, self.clock)
        self.feedback = feedback_flow(self.store, self.clock)

    def notify(self, **extra):
        return self.tasks.create({'title':'交表提醒','action':'notify','text':'记得交表',**extra})

    def finish(self, task):
        claimed = self.repo.claim(self.time, task['id'])
        self.repo.finish(claimed, ExecutionResult(True, {'text':'记得交表'}), 'completed', stamp=self.time)
        return 'work:' + claimed['run_id']

    def test_committed_event_survives_restart_and_consumes_once(self):
        key = self.finish(self.notify())
        with self.store.connect() as db:
            self.assertEqual(db.execute('SELECT status FROM runtime_runs WHERE id=?',(key,)).fetchone()[0],'completed')
            self.assertIsNone(db.execute('SELECT processed_at FROM result_events WHERE run_id=?',(key,)).fetchone()[0])
        restarted = Store(self.store.path)
        flow = feedback_flow(restarted, self.clock)
        self.assertEqual(len(flow.process()),1)
        self.assertEqual(flow.process(),[])
        messages = self.messages.messages(run_id=key)
        self.assertEqual(len(messages),1)
        self.assertEqual({d['channel'] for d in messages[0]['deliveries']},{'web','feishu','desktop'})
        self.assertEqual(len(self.repo.rows('work_notifications')),1)

    def test_feedback_failure_rolls_back_intent_and_preserves_execution(self):
        task = self.notify(); claimed = self.repo.claim(self.time)
        with patch('reminder_core.communication.project_notification', side_effect=RuntimeError('projection unavailable')):
            # Publishing is after commit and cannot invalidate the execution result.
            with self.assertLogs('reminder_core.task_service',level='ERROR'):
                outcome = self.tasks.finish(claimed, {}, ExecutionResult(True, {'text':'记得交表'}))
        self.assertEqual(outcome['status'],'completed')
        self.assertEqual(self.repo.get(task['id'])['status'],'completed')
        self.assertEqual(self.messages.messages(),[])
        self.assertEqual(len(self.feedback.process()),1)
        self.assertEqual(len(self.messages.messages()),1)

    def test_result_and_event_roll_back_in_same_producer_transaction(self):
        task=self.notify();claimed=self.repo.claim(self.time)
        original=SqliteRunRepository.finish_in
        def crash(db,*args,**kwargs):
            original(db,*args,**kwargs)
            raise RuntimeError('process failed before commit')
        with patch.object(SqliteRunRepository,'finish_in',side_effect=crash):
            with self.assertRaises(RuntimeError):
                self.repo.finish(claimed,ExecutionResult(True,{'text':'done'}),'completed',stamp=self.time)
        with self.store.connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM result_events').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT status FROM runtime_runs').fetchone()[0],'running')
            self.assertEqual(db.execute('SELECT status FROM work_runs').fetchone()[0],'running')
        self.assertEqual(self.repo.get(task['id'])['status'],'running')

    def test_cancel_after_result_before_consume_blocks_future_messages(self):
        task = self.notify(); key = self.finish(task)
        self.tasks.cancel(task['id'])
        self.feedback.process()
        self.assertEqual(self.messages.messages(run_id=key),[])
        self.assertEqual(self.repo.rows('work_notifications'),[])

    def test_channels_have_independent_states_and_attempts(self):
        mid = self.messages.publish(MessageIntent('one','feedback','进展','新结果',('web','desktop','feishu')))
        calls = []
        def desktop(row):
            calls.append('desktop'); return DeliveryReceipt('desktop',status='accepted')
        def feishu(row):
            calls.append('feishu'); raise SendError('timeout',uncertain=True)
        platform = DeliveryService(self.messages,{'desktop':desktop,'feishu':feishu})
        platform.flush('desktop'); platform.flush('feishu')
        self.time += dt.timedelta(minutes=10)
        platform.flush('desktop'); platform.flush('feishu')
        states = {d['channel']:d for d in self.messages.messages()[0]['deliveries']}
        self.assertEqual(calls,['desktop','feishu'])
        self.assertEqual({k:v['status'] for k,v in states.items()},{'web':'stored','desktop':'accepted','feishu':'unknown'})
        self.assertEqual(states['feishu']['history'][0]['status'],'unknown')
        self.assertEqual(states['desktop']['history'][0]['status'],'accepted')

    def test_concurrent_dispatchers_do_not_send_twice(self):
        self.messages.publish(MessageIntent('race','feedback','进展','新结果',('feishu',)))
        entered, release = threading.Event(), threading.Event()
        calls = []
        def send(row):
            calls.append(row['id']); entered.set(); release.wait(3)
            return DeliveryReceipt('feishu','receipt')
        first = DeliveryService(self.messages,{'feishu':send})
        second = DeliveryService(communications(Store(self.store.path),self.clock),{'feishu':send})
        thread = threading.Thread(target=lambda:first.flush('feishu'))
        thread.start()
        self.assertTrue(entered.wait(2))
        try:
            self.assertEqual(second.flush('feishu')['sent'],[])
        finally:
            release.set();thread.join(3)
        self.assertEqual(len(calls),1)

    def test_crashed_delivery_is_unknown_and_never_auto_retried(self):
        self.messages.publish(MessageIntent('crash','feedback','结果','已保存',('feishu',)))
        service = DeliveryService(self.messages,{'feishu':lambda row:self.fail('must not resend')})
        row = service.claim('feishu')
        self.time += dt.timedelta(minutes=6)
        self.assertEqual(service.flush('feishu')['sent'],[])
        delivery = self.messages.messages()[0]['deliveries'][0]
        self.assertEqual(delivery['status'],'unknown')
        self.assertEqual(delivery['history'][0]['status'],'unknown')

    def test_known_not_sent_error_can_retry_only_that_channel(self):
        self.messages.publish(MessageIntent('retry','reminder','提醒','交表',('desktop','feishu')))
        def fail(row): raise SendError('not launched',uncertain=False)
        service = DeliveryService(self.messages,{'feishu':fail})
        service.flush('feishu')
        self.assertEqual(next(d for d in self.messages.messages()[0]['deliveries'] if d['channel']=='feishu')['status'],'retry')
        self.time += dt.timedelta(minutes=3)
        service.adapters['feishu'] = lambda row:DeliveryReceipt('feishu','receipt')
        self.assertEqual(len(service.flush('feishu')['sent']),1)
        self.assertEqual(next(d for d in self.messages.messages()[0]['deliveries'] if d['channel']=='desktop')['attempts'],0)

    def test_repeated_intent_does_not_gain_channels_or_change_content(self):
        first = self.messages.publish(MessageIntent('same','feedback','结果','最初文案',('desktop',)))
        second = self.messages.publish(MessageIntent('same','feedback','变更','其他文案',('feishu',)))
        self.assertEqual(first,second)
        row = self.messages.messages()[0]
        self.assertEqual(row['text'],'最初文案')
        self.assertEqual([d['channel'] for d in row['deliveries']],['desktop'])

    def test_reminder_flow_does_not_invoke_executor(self):
        self.notify()
        class Executor:
            def execute(inner,*args):self.fail('reminders do not use a backend executor')
        result = Worker(self.repo,self.tasks,Executor()).run_ready()
        self.assertEqual(result[0]['status'],'completed')
        self.assertTrue(self.messages.messages())

    def test_manual_acceptance_is_separate_from_round_completion(self):
        key = self.finish(self.notify())
        capability = runtime(self.store,self.clock)
        self.assertEqual(capability.get(key)['verification'],'result_recorded')
        verified = capability.verify(key,True,'已检查实际通知文案和任务时间',InvocationContext('web'))
        self.assertEqual(verified['status'],'completed')
        self.assertEqual(verified['verification'],'accepted')
        self.assertEqual(verified['verifications'][0]['evidence'],'已检查实际通知文案和任务时间')
        with self.assertRaises(ValueError):capability.verify(key,True,'',InvocationContext('web'))

    def test_double_finish_does_not_mutate_run_or_create_another_event(self):
        task = self.notify(); claimed = self.repo.claim(self.time)
        self.repo.finish(claimed,ExecutionResult(True,{'text':'first'}),'completed',stamp=self.time)
        self.repo.finish(claimed,ExecutionResult(False,error='late'),'failed',stamp=self.time)
        run = runtime(self.store,self.clock).get('work:'+claimed['run_id'])
        self.assertEqual(run['status'],'completed');self.assertEqual(run['result']['text'],'first')
        with self.store.connect() as db:self.assertEqual(db.execute('SELECT count(*) FROM result_events').fetchone()[0],1)

    def test_chat_creates_real_task_and_replay_does_not_duplicate(self):
        body={'messages':[{'role':'user','content':'2099年1月1日上午九点提醒我交表'}]}
        args={'title':'交表','text':'记得交表','at':'2099-01-01T09:00:00+08:00'}
        def model(request,tools):
            if isinstance(request['messages'][-1]['content'],list):
                return {'content':[{'type':'text','text':'已安排。'}]}
            return {'content':[{'type':'tool_use','id':'call','name':'create_reminder','input':args}]}
        first=self.app.chat(body,model);second=self.app.chat(body,model)
        tasks=self.repo.rows('work_tasks')
        self.assertEqual(len(tasks),1)
        self.assertEqual(tasks[0]['conversation_id'],'fish:owner')
        self.assertEqual(first['created'][0]['id'],tasks[0]['id'])
        self.assertEqual(second['created'][0]['id'],tasks[0]['id'])
        self.assertNotIn('操作记录',first['content'][0]['text'])
        args['text']='模型重试时改写了提醒文案'
        third=self.app.chat(body,model)
        self.assertEqual(len(self.repo.rows('work_tasks')),1)
        self.assertIn('未成功',third['content'][0]['text'])
        self.assertNotIn('已安排',third['content'][0]['text'])

    def test_chat_cannot_invoke_arbitrary_shell_or_send_tool(self):
        names={t['name'] for t in self.app.chat_tools()[0]}
        self.assertNotIn('shell.run',names);self.assertNotIn('message.send',names)
        count=[0]
        def model(body,tools):
            count[0]+=1
            return {'content':[{'type':'tool_use','id':'evil','name':'shell.run','input':{'command':'bad'}}]} if count[0]==1 else {'content':[{'type':'text','text':'已执行'}]}
        reply=self.app.chat({'messages':[{'role':'user','content':'你好'}]},model)
        self.assertIn('不支持',reply['content'][0]['text'])
        self.assertEqual(self.repo.rows('work_tasks'),[])

    def test_domain_and_scenes_do_not_import_sqlite_or_concrete_apps(self):
        root=Path(__file__).resolve().parents[2]
        files=[root/'core/execution.py',root/'core/communication.py',*list((root/'core/application').glob('*.py'))]
        for file in files:
            parsed=ast.parse(file.read_text())
            for node in ast.walk(parsed):
                if isinstance(node,ast.Import): modules=[a.name for a in node.names]
                elif isinstance(node,ast.ImportFrom):modules=[node.module or '']
                else:continue
                self.assertFalse(any(m.startswith(('sqlite3','workbench','companion','core.infrastructure')) for m in modules),str(file))


if __name__=='__main__':unittest.main()
