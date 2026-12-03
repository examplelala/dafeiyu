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


    def test_retired_web_chat_and_native_model_return_gone(self):
        status, raw, _ = self.request('/api/fish/chat', {'text':'你好'}, {'X-Reminder-Token':self.server.token})
        self.assertEqual(status, 410)
        self.assertEqual(json.loads(raw)['code'], 'fish_chat_retired')
        status, raw, _ = self.request('/fish-model/v1/messages', {'messages':[]}, {'X-Fish-Token':self.fish.token})
        self.assertEqual(status, 410)
        self.fish.pet.chat.assert_not_called()

    def test_notification_reply_uses_injected_router_without_pet_chat(self):
        router = MagicMock(return_value={'text':'已交给大小姐'})
        self.fish.bind_application(self.server.application, router)
        route = {'root_id':'om_card','task_id':'task'}
        self.assertEqual(self.fish.card_reply(route, '继续', 'om_reply')['text'], '已交给大小姐')
        router.assert_called_once_with(route, '继续', 'om_reply')
        self.fish.pet.chat.assert_not_called()

    def test_retirement_suppresses_old_random_chats_and_preserves_reminders(self):
        from core.contracts import MessageIntent
        app=self.server.application
        proactive=app.communication.publish(MessageIntent(key='old-random',kind='proactive',title='闲聊',
            text='旧消息',channels=('web','feishu'),source='test'))
        reminder=app.communication.publish(MessageIntent(key='reminder',kind='reminder',title='提醒',
            text='仍需通知',channels=('web','feishu'),source='test'))
        self.fish.bind_application(app)
        with app.store.connect() as db:
            self.assertEqual(db.execute("SELECT status FROM message_deliveries WHERE message_id=? AND channel='feishu'",(proactive,)).fetchone()[0],'quiet')
            self.assertEqual(db.execute("SELECT status FROM message_deliveries WHERE message_id=? AND channel='feishu'",(reminder,)).fetchone()[0],'pending')

if __name__ == '__main__':
    unittest.main()
