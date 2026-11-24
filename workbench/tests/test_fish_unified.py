"""Exercise one listener, native authentication and independent pet lifecycle."""
import http.client
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from serve import Console

adapter = Path(__file__).resolve().parents[2]/'companion'
if not adapter.exists(): adapter = adapter.with_name('fish-companion')
spec = importlib.util.spec_from_file_location('_fish_test', adapter/'__init__.py', submodule_search_locations=[str(adapter)])
package = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = package
spec.loader.exec_module(package)
from _fish_test import common, events, service


class UnifiedFishTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.addCleanup(self.temp.cleanup)
        for module in (common, events, service):
            patcher = patch.object(module, 'DATA', self.root/'fish-data')
            patcher.start()
            self.addCleanup(patcher.stop)
        self.fish = service.FishService()
        progress = patch.object(self.fish, 'chat_progress', return_value=MagicMock())
        self.progress = progress.start()
        self.addCleanup(progress.stop)
        self.fish.pet = MagicMock()
        self.fish.pet.health.return_value = {'ready': True}
        self.server = Console(('127.0.0.1', 0), self.root/'work.sqlite3', 'remote-password', allow_local=True)
        self.server._fish = self.fish
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.close)

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def request(self, path, body=None, headers=None):
        conn = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=5)
        try:
            conn.request('GET' if body is None else 'POST', path,
                         None if body is None else json.dumps(body), headers or {})
            response = conn.getresponse()
            return response.status, response.read(), response.getheader('Content-Type')
        finally:
            conn.close()

    def test_native_token_is_separate_from_browser_and_never_forwarded(self):
        path = '/fish-model/v1/messages'
        body = {'messages': [], 'stream': True}
        with patch.object(service, 'generate', return_value={'content': [{'type': 'text', 'text': '在的。'}]}) as generate:
            self.assertEqual(self.request(path, body)[0], 403)
            self.assertEqual(self.request(path, body, {'X-Reminder-Token': self.server.token})[0], 403)
            native = {'x-api-key': self.fish.token}
            self.assertEqual(self.request(path, body, native|{'X-Forwarded-For': '1.2.3.4'})[0], 403)
            self.assertEqual(self.request(path, body, native|{'Origin': 'https://bad.example'})[0], 403)
            self.server.allow_local = False  # Desktop auth also works without a browser login.
            status, raw, kind = self.request(path, body, native)
            self.assertEqual(status, 200)
            self.assertIn('text/event-stream', kind)
            self.assertIn(b'event: message_stop', raw)
            self.assertEqual(generate.call_count, 1)
            self.assertEqual(self.request('/api/settings', {}, native)[0], 401)
            self.server.allow_local = True
            self.assertEqual(self.request('/api/settings', {}, native)[0], 403)
            self.assertNotIn(self.fish.token.encode(), self.request('/fish')[1])

    def test_nested_chat_callback_uses_same_port_without_deadlock(self):
        reply = {'content': [{'type': 'text', 'text': '同一个入口连接好了。'}]}
        def pet_chat(text):
            status, raw, _ = self.request('/fish-model/v1/messages', {'messages': [{'role': 'user', 'content': text}]}, {'x-api-key': self.fish.token})
            self.assertEqual(status, 200)
            return {'ok': True, 'text': json.loads(raw)['content'][0]['text']}
        self.fish.pet.chat.side_effect = pet_chat
        with patch.object(service, 'generate', return_value=reply):
            status, raw, _ = self.request('/api/fish/chat', {'text': '你好'}, {'X-Reminder-Token': self.server.token})
            self.assertEqual(status, 200)
            self.assertIn('同一个入口', json.loads(raw)['text'])

    def test_hosted_chat_tools_create_once_and_keep_receipts_out_of_the_reply(self):
        self.fish.bind_application(self.server.application)
        def generate(body, **kwargs):
            self.assertTrue(kwargs['tools'])
            if isinstance(body['messages'][-1]['content'],list):
                return {'content':[{'type':'text','text':'已创建提醒。'}],'stop_reason':'end_turn'}
            return {'content':[{'type':'tool_use','id':'create','name':'create_reminder','input':
                {'title':'交表','text':'记得交表','at':'2099-01-01T09:00:00+08:00'}}]}
        body={'messages':[{'role':'user','content':'2099年1月1日九点提醒交表'}],'stream':True}
        with patch.object(service,'generate',side_effect=generate), patch.object(service,'system_context',return_value='真实上下文'):
            for _ in range(2):
                code,raw,kind=self.request('/fish-model/v1/messages',body,{'x-api-key':self.fish.token})
                self.assertEqual(code,200);self.assertIn('text/event-stream',kind)
                task=self.server.repository.rows('work_tasks')[0]
                self.assertNotIn(task['id'],raw.decode())
                self.assertNotIn('操作记录',raw.decode())
        self.assertEqual(len(self.server.repository.rows('work_tasks')),1)
        self.assertEqual(task['conversation_id'],'fish:owner')
        self.assertTrue(self.progress.called)

    def test_exit_leaves_workbench_alive_and_reconnect_can_resume(self):
        class Observer:
            def __init__(self, feed, stop, activity=None): self.stop = stop
            def start(self): pass
            def is_alive(self): return not self.stop.is_set()
        with patch.object(service, 'Observer', Observer):
            self.assertEqual(self.request('/api/fish/connect', {}, {'X-Reminder-Token': self.server.token})[0], 403)
            native = {'X-Fish-Token': self.fish.token}
            self.assertEqual(self.request('/api/fish/connect', {}, native)[0], 200)
            self.assertTrue(self.fish.health()['active'])
            self.assertEqual(self.request('/api/fish/exit', {}, {'X-Reminder-Token': self.server.token})[0], 200)
            self.assertTrue(self.fish.stop.is_set())
            self.assertFalse(self.fish.closed)
            self.assertEqual(self.request('/api/state')[0], 200)
            self.fish.pet.call.assert_called_with('/shutdown', {})
            self.assertEqual(self.request('/api/fish/connect', {}, native)[0], 200)
            self.assertTrue(self.fish.health()['active'])

    def test_model_busy_and_invalid_request_release_lock(self):
        self.fish.model_lock.acquire()
        try:self.assertEqual(self.request('/fish-model/v1/messages', {'messages': []}, {'x-api-key': self.fish.token})[0], 429)
        finally:self.fish.model_lock.release()
        with patch.object(service, 'generate', side_effect=ValueError('消息无效')):
            self.assertEqual(self.fish.model_reply({})[0], 400)
        self.assertFalse(self.fish.model_lock.locked())

    def test_memory_textarea_appends_an_entry_and_skips_duplicates(self):
        body = {'name': '小鱼', 'user_name': '你', 'entry_text': '重要通知先说结论和时间。'}
        saved = self.fish.operation('memory', body)
        self.assertEqual(saved['added'], 1)
        self.assertIn('重要通知先说结论和时间。',
                      [entry['text'] for entry in common.memory()['entries']])
        self.assertEqual(self.fish.operation('memory', body)['added'], 0)

    def test_memory_survives_service_recreation_and_hide_does_not_stop_it(self):
        self.fish.operation('memory', {'name': '小鱼', 'notes': '请简洁一些。'})
        another = service.FishService()
        try:
            self.assertEqual(another.token, self.fish.token)
            self.assertEqual(common.memory()['notes'], '请简洁一些。')
            self.fish.operation('hide', {})
            self.fish.pet.call.assert_called_with('/dsh-pet-7340/pet-display', {'id': 'main', 'display': 'web'})
            self.assertFalse(self.fish.stop.is_set())
        finally:another.close()


if __name__ == '__main__':
    unittest.main()
