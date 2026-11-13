import http.client
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app import agent_chat
from serve import Console


class AgentSessionDeleteTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.directory=Path(self.temp.name)
        self.path=self.directory/'daxiaojie.json'
        self.key='feishu:'+agent_chat.AGENTS['daxiaojie']['chat_id']+':owner'
        self.data={'user_sessions':{self.key:['s1','s2']},'active_session':{self.key:'s2'},'sessions':{
            's1':{'agent_session_id':'native-1','history':[]},'s2':{'agent_session_id':'native-2','history':[]}}}
        self.save()
        self.patcher=patch.object(agent_chat,'_sessions_dir',return_value=self.directory)
        self.patcher.start();self.addCleanup(self.patcher.stop)

    def save(self):self.path.write_text(json.dumps(self.data))

    def test_deletes_exact_selected_session_through_live_owner_socket_then_reads_back(self):
        def run(command,**kwargs):
            payload=json.loads(kwargs['input'])
            self.assertEqual(payload,{'project':'daxiaojie','session_key':self.key,'session_id':'s1','agent_session_id':'native-1'})
            self.assertIn('/sessions/delete',command[-1]);self.assertNotIn('lark-cli',command)
            del self.data['sessions']['s1'];self.data['user_sessions'][self.key].remove('s1');self.save()
            return subprocess.CompletedProcess(command,0,json.dumps({'status':200,'data':{'deleted':True,'session_id':'s1'}}),'')
        result=agent_chat.delete_session('daxiaojie','s1','native-1',run=run)
        self.assertTrue(result['deleted'])
        self.assertEqual([s['id'] for s in agent_chat.sessions('daxiaojie')['sessions']],['s2'])

    def test_stale_or_foreign_selection_never_calls_delete_service(self):
        run=Mock()
        with self.assertRaises(ValueError):agent_chat.delete_session('daxiaojie','s99','native-1',run=run)
        with self.assertRaises(agent_chat.SessionConflict):agent_chat.delete_session('daxiaojie','s1','changed',run=run)
        run.assert_not_called()

    def test_rejects_a_claimed_success_if_record_still_exists(self):
        run=Mock(return_value=subprocess.CompletedProcess([],0,json.dumps({'status':200,'data':{'deleted':True}}),''))
        with self.assertRaisesRegex(RuntimeError,'尚未同步'):agent_chat.delete_session('daxiaojie','s1','native-1',run=run)
        self.assertIn('s1',self.data['sessions'])

    def test_busy_and_timeout_do_not_retry_or_hide_the_session(self):
        run=Mock(return_value=subprocess.CompletedProcess([],0,json.dumps({'status':409,'data':{'error':'agent_busy'}}),''))
        with self.assertRaisesRegex(agent_chat.SessionConflict,'正在处理'):agent_chat.delete_session('daxiaojie','s1','native-1',run=run)
        run.assert_called_once()
        run=Mock(side_effect=subprocess.TimeoutExpired('control',80))
        with self.assertRaisesRegex(RuntimeError,'暂未确认'):agent_chat.delete_session('daxiaojie','s1','native-1',run=run)
        run.assert_called_once();self.assertIn('s1',self.data['sessions'])


class AgentSessionDeleteHTTPTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.server=Console(('127.0.0.1',0),Path(self.temp.name)/'test.sqlite3','password-test',allow_local=True)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start();self.addCleanup(self.close)
    def close(self):
        self.server.shutdown();self.server.server_close();self.thread.join(2);self.temp.cleanup()
    def request(self,headers):
        c=http.client.HTTPConnection('127.0.0.1',self.server.server_port)
        c.request('POST','/api/agents/daxiaojie/sessions/delete',json.dumps({'session_id':'s1','agent_session_id':'native-1'}),headers)
        r=c.getresponse();result=r.status,json.loads(r.read());c.close();return result
    def test_delete_uses_existing_login_origin_and_page_capability_checks(self):
        with patch.object(agent_chat,'delete_session',return_value={'deleted':True,'session_id':'s1'}) as delete:
            status,data=self.request({});self.assertEqual(status,403);self.assertEqual(data['code'],'page_token_expired')
            self.assertNotIn('本机',data['error'])
            self.assertEqual(self.request({'X-Reminder-Token':self.server.token,'Origin':'https://evil.test'})[0],403)
            delete.assert_not_called()
            self.assertEqual(self.request({'X-Reminder-Token':self.server.token})[0],200)
            delete.assert_called_once_with('daxiaojie','s1','native-1')
