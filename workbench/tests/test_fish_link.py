import http.client,json,sys,tempfile,threading,unittest
from pathlib import Path
from unittest.mock import patch, MagicMock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from serve import Console
from reminder_core.fish_link import fish_notification

class FishLinkHTTPTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.server=Console(('127.0.0.1',0),Path(self.temp.name)/'test.sqlite3','test-passphrase')
  self.server._fish=MagicMock()
  self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start();self.addCleanup(self.close)
 def close(self):self.server.shutdown();self.server.server_close();self.thread.join();self.temp.cleanup()
 def request(self,path,body=None,headers=None):
  conn=http.client.HTTPConnection('127.0.0.1',self.server.server_port)
  conn.request('GET' if body is None else 'POST',path,None if body is None else json.dumps(body),headers or {})
  res=conn.getresponse();raw=res.read();status=res.status;conn.close();return status,raw
 def test_fish_history_and_chat_use_existing_auth_and_do_not_expose_bridge_key(self):
  self.assertEqual(self.request('/api/fish/history')[0],401)
  self.server.allow_local=True
  with patch('app.routes.fish_request',return_value={'ok':True,'messages':[]}) as fish:
   self.assertEqual(self.request('/api/fish/history')[0],200)
   fish.assert_called_with('history',service=self.server._fish)
   self.assertEqual(self.request('/api/fish/chat',{'text':'你好'})[0],403)
   headers={'X-Reminder-Token':self.server.token}
   self.assertEqual(self.request('/api/fish/chat',{'text':'你好'},headers|{'Origin':'https://bad.example'})[0],403)
   self.assertEqual(self.request('/api/fish/chat',{'text':'你好'},headers)[0],410)
   self.assertNotEqual(fish.call_args.args[0], 'chat')
   self.assertEqual(self.request('/api/fish/arbitrary',{},headers)[0],400)
   status,html=self.request('/fish');self.assertEqual(status,200);self.assertIn(b'name="reminder-token"',html);self.assertIn(b'data-view="daxiaojie"',html);self.assertNotIn(b'{{TOKEN}}',html)
 def test_notification_and_skill_endpoints_require_owner_auth_and_token(self):
  self.assertEqual(self.request('/api/notifications')[0],401)
  self.assertEqual(self.request('/api/assistant/tools')[0],401)
  self.server.allow_local=True
  with patch('serve.Handler.local_request',return_value=True):
   status,body=self.request('/api/notifications');self.assertEqual(status,200)
   self.assertEqual(json.loads(body),{'notifications':[]})
   request={'tool':'read_tasks','arguments':{},'request_key':'read-one','user_text':'查看任务'}
   self.assertEqual(self.request('/api/assistant/tools/invoke',request)[0],403)
   status,body=self.request('/api/assistant/tools/invoke',request,{'X-Reminder-Token':self.server.token})
   self.assertEqual(status,200);self.assertIn('result',json.loads(body))
   status,_=self.request('/notifications.js');self.assertEqual(status,200)

 def test_notifications_preserve_original_facts(self):
  original='预约截止：2026-10-30 12:00\n来源：https://example.com/notice'
  wrapped=fish_notification(original);self.assertTrue(wrapped.endswith(original));self.assertIn('小鱼',wrapped)
  self.assertIsNone(fish_notification(None))
  self.assertEqual(fish_notification(original,reminder=False),original)

if __name__=='__main__':unittest.main()
