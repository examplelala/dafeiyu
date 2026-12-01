"""Assistant routing and migration use an isolated database and fake transport."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock
from test_local_windows import FakeBridge
from store import Store
from app.local_windows import LocalWindows
from app import agent_chat

class RecordingBridge(FakeBridge):
    def __init__(self,*args):super().__init__(*args);self.requests=[]
    def rest(self,method,path='/bridge/sessions',query=None,body=None):
        self.requests.append((method,query,body))
        return super().rest(method,path,query,body)

class HakimiWindowsTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name);self.store=Store(self.root/'test.sqlite3')
        path=self.root/'input-secrets/local-windows/bridge.json';path.parent.mkdir(parents=True)
        path.write_text(json.dumps({'enabled':True,'project':'daxiaojie-web','assistants':{'hakimi':{'enabled':True,'project':'hakimi-web'}}}))
        self.service=LocalWindows(self.store,RecordingBridge,start=False);self.addCleanup(self.service.close)
    def test_windows_history_commands_and_rest_stay_with_owner(self):
        dax=self.service.create()['window'];hak=self.service.create(agent_id='hakimi')['window']
        self.assertEqual([w['id'] for w in self.service.listing()['windows']],[dax['id']])
        self.assertEqual([w['id'] for w in self.service.listing(agent_id='hakimi')['windows']],[hak['id']])
        self.assertEqual(hak['session_key'],'web:hakimi:'+hak['id'])
        self.service.send(hak['id'],'hello','a'*32)
        self.assertEqual(self.service.bridge.sent[-1]['project'],'hakimi-web')
        self.service.stop(hak['id']);self.assertEqual(self.service.bridge.sent[-1]['project'],'hakimi-web')
        self.service.reconcile(hak['id']);self.assertEqual(self.service.bridge.requests[-1][1]['project'],'hakimi-web')
        self.assertEqual(self.service.snapshot(dax['id'])['turns'],[])
    def test_foreign_frames_do_not_change_hakimi_turn(self):
        hak=self.service.create(agent_id='hakimi')['window'];self.service.send(hak['id'],'hello','a'*32)
        turn=self.service.snapshot(hak['id'])['turns'][-1]
        self.service.receive({'type':'turn_result','session_key':'web:daxiaojie:'+hak['id'],'reply_ctx':turn['id'],'status':'completed','final_text':'foreign'})
        self.assertEqual(self.service.snapshot(hak['id'])['turns'][-1]['status'],'sending')
    def test_old_windows_keep_daxiaojie_ownership_after_migration(self):
        old=self.service.create()['window']
        with self.store.connect() as db:
            db.execute('DROP INDEX idx_local_windows_agent');db.execute('ALTER TABLE local_windows DROP COLUMN agent_id')
        restarted=LocalWindows(self.store,RecordingBridge,start=False);self.addCleanup(restarted.close)
        self.assertEqual(restarted.window(old['id'])['agent_id'],'daxiaojie')
        self.assertEqual(restarted.listing(agent_id='hakimi')['windows'],[])
    def test_pending_feishu_does_not_send_or_read_unbound_chat(self):
        path=self.root/'input-secrets/hakimi/feishu.json'
        with mock.patch.object(agent_chat,'HAKIMI_CONFIG',path), \
             mock.patch.object(agent_chat,'_sessions_dir',lambda:self.root/'sessions'):
            self.assertEqual(agent_chat.agent('hakimi')['name'],'哈基米')
            self.assertTrue(agent_chat.state('hakimi')['pending_setup'])
            self.assertEqual(agent_chat.messages('hakimi')['messages'],[])
            with self.assertRaises(ValueError):agent_chat.send('hakimi','hello')

class HakimiHTTPTests(unittest.TestCase):
    from test_local_windows import LocalWindowHTTPTests as Fixture
    request=Fixture.request
    close_server=Fixture.close_server
    def setUp(self):self.Fixture.setUp(self)
    def test_http_routes_reject_cross_assistant_access(self):
        self.service.assistants['hakimi']={'enabled':True,'project':'hakimi-web','name':'哈基米'}
        dax=self.service.create()['window'];hak=self.service.create(agent_id='hakimi')['window']
        base='/api/agents/hakimi/windows'
        self.assertEqual(self.request(base)[1]['windows'][0]['id'],hak['id'])
        self.assertEqual(self.request(base+'/'+hak['id'])[0],200)
        self.assertEqual(self.request('/api/local-windows/'+hak['id'])[0],400)
        self.assertEqual(self.request(base+'/'+dax['id'])[0],400)
        self.assertEqual(self.request('/api/local-windows/'+hak['id']+'/owner')[1]['agent_id'],'hakimi')

    def test_hakimi_patch_upload_archive_and_delete_use_same_boundary(self):
        import base64
        self.service.assistants['hakimi']={'enabled':True,'project':'hakimi-web','name':'哈基米'}
        hak=self.service.create(agent_id='hakimi')['window'];url='/api/agents/hakimi/windows/'+hak['id']
        self.assertEqual(self.request(url,{'push_mode':'auto'},'PATCH',token=False)[0],403)
        self.assertEqual(self.request(url,{'push_mode':'auto'},'PATCH')[0],200)
        self.assertEqual(self.request(url,{'title':'验收窗口'},'PATCH')[1]['window']['title'],'验收窗口')
        image={'mime_type':'image/png','data':base64.b64encode(b'x'*20000).decode()}
        code,snapshot=self.request(url+'/send',{'text':'image','client_id':'a'*32,'images':[image]})
        self.assertEqual(code,202)
        self.service.receive({'type':'turn_result','session_key':hak['session_key'],'reply_ctx':snapshot['turns'][-1]['id'],'status':'completed','final_text':'ok'})
        self.service.bridge.sessions[hak['session_key']]['busy']=False
        self.assertEqual(self.request(url,{},'DELETE')[0],200)
