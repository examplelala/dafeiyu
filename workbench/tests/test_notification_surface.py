"""Offline behavior of notification projection, task replies and skill calls."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parents[2])]
from store import Store
from reminder_core.repository import TaskRepository
from reminder_core.task_service import TaskService
from reminder_core.autocontinue import AutoContinue
from reminder_core.execution.service import ExecutionService
from app.application import Application
from app.assistant_tools import invoke, schemas
from app.notifications import recent_notifications
from app.notification_replies import NotificationReplies
from core.contracts import MessageIntent


class NotificationSurfaceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name)/'test.sqlite3')
        repo = TaskRepository(self.store)
        self.app = Application(self.store, repo, TaskService(repo), AutoContinue(self.store), ExecutionService(self.store))
        self.addCleanup(self.app.close)

    def test_skill_creation_replays_receipt_without_duplicate_task(self):
        request = {'tool':'create_reminder','arguments':{'title':'交表','text':'交表','at':'2099-01-01T09:00:00+08:00'},
                   'request_key':'request-one','user_text':'2099年1月1日上午九点提醒我交表'}
        first = invoke(self.app, request)
        second = invoke(self.app, request)
        self.assertEqual(first['result'], second['result'])
        self.assertTrue(second['replayed'])
        self.assertEqual(len(self.app.repository.rows('work_tasks')), 1)
        changed = dict(request, arguments=dict(request['arguments'], title='另一个任务'))
        with self.assertRaisesRegex(ValueError, '参数已变化'):
            invoke(self.app, changed)

    def test_skill_rejects_unregistered_and_incomplete_operations(self):
        for body in ({'tool':'shell','request_key':'a'}, {'tool':'create_reminder','request_key':'b','arguments':{}},
                     {'tool':'read_tasks','request_key':'c','arguments':{'unexpected':True}}):
            with self.assertRaises(ValueError): invoke(self.app, body)
        self.assertEqual(self.app.repository.rows('work_tasks'), [])
        self.assertNotIn('remember', {item['name'] for item in schemas(self.app)['tools']})

    def test_notification_projection_preserves_delivery_uncertainty_and_task_target(self):
        from reminder_core.settings import now
        message = self.app.communication.publish(MessageIntent(key='notice',kind='feedback',title='测试结果',
            text='实际结果',channels=('web','feishu'),source='test',run_id='work:real-run',task_id='task'))
        self.app.communication.publish(MessageIntent(key='old-chat',kind='proactive',title='旧闲聊',
            text='历史内容',channels=('web',),source='test'))
        with self.store.connect() as db:
            db.execute("UPDATE message_deliveries SET status='unknown' WHERE message_id=? AND channel='feishu'", (message,))
        rows = recent_notifications(self.store)['notifications']
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['destination'], {'run_id':'work:real-run'})
        self.assertIn({'channel':'feishu','status':'unknown'}, rows[0]['deliveries'])
        self.assertFalse(any('target' in delivery or 'receipt' in delivery for delivery in rows[0]['deliveries']))

    def test_judge_answer_uses_original_handler_without_opening_a_conversation(self):
        self.app.answer_judge = Mock(return_value={'content':[{'text':'答案已收到'}]})
        provider = Mock()
        router = NotificationReplies(self.app, provider)
        result = router({'task_id':'task','judge_question_id':'question'}, '方案二', 'om_answer')
        self.assertEqual(result, {'text':'答案已收到'})
        self.app.answer_judge.assert_called_once_with('task','question','方案二','om_answer')
        provider.assert_not_called()

    def test_unavailable_daxiaojie_does_not_claim_dispatch(self):
        windows = Mock(enabled=True,connected=False)
        result = NotificationReplies(self.app, lambda:windows)({'root_id':'om_root'}, '核对一下', 'om_reply')
        self.assertIn('尚未转交执行', result['text'])
        windows.create.assert_not_called()

    def test_notification_followup_uses_stable_window_and_request_ids(self):
        windows = Mock(enabled=True,connected=True)
        windows.create.side_effect=lambda title, identity: {'window':{'id':identity}}
        windows.send.return_value={'turns':[{'status':'accepted'}]}
        route={'root_id':'om_root','title':'提醒','text':'旧通知只是背景'}
        router=NotificationReplies(self.app,lambda:windows)
        for _ in range(2): self.assertIn('已交给大小姐',router(route,'核对后取消','om_reply')['text'])
        calls=windows.send.call_args_list
        self.assertEqual(calls[0], calls[1])
        self.assertEqual(len(calls[0].args[0]),32)
        self.assertEqual(len(calls[0].args[2]),32)
        self.assertIn('用户本次原话：\n核对后取消',calls[0].args[1])


if __name__ == '__main__': unittest.main()
