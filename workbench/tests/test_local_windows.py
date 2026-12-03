import http.client
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from store import Store
from app.local_windows import LocalWindows,WindowConflict
from app.agent_bridge import BridgeUnavailable
from core.communication import DeliveryService
from core.infrastructure.messaging_repository import communications

class FakeBridge:
    def __init__(self,config,receive,changed):
        self.connected=True;self.receive=receive;self.sessions={};self.sent=[];self.permission=None
    def start(self):return self
    def close(self):pass
    def rest(self,method,path='/bridge/sessions',query=None,body=None):
        key=(body or query)['session_key']
        if method=='GET' and path=='/bridge/sessions':
            s=self.sessions.get(key);return {'sessions':[s] if s else []}
        if method=='POST':
            value={'id':'s'+str(len(self.sessions)+1),'name':body.get('name'),'busy':False,'permission':None,'boot_id':'boot','agent_session_id':''}
            self.sessions[key]=value;return value
        if method=='DELETE':self.sessions.pop(key,None);return {}
        value=dict(self.sessions[key]);value['permission']=self.permission
        return value
    def send(self,payload):
        self.sent.append(payload)
        if payload['type']=='message':
            self.sessions[payload['session_key']]['busy']=payload['content']!='/stop'
        if payload.get('action'):self.permission=None

class LocalWindowTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.store=Store(self.root/'work.sqlite3')
        secret=self.root/'input-secrets/local-windows/bridge.json';secret.parent.mkdir(parents=True)
        secret.write_text(json.dumps({'enabled':True,'url':'http://127.0.0.1:9810','token':'SECRET_MUST_NOT_LEAK','project':'local'}))
        self.service=LocalWindows(self.store,FakeBridge,start=False);self.addCleanup(self.service.close)
    def window(self):return self.service.create()['window']
    def submit(self,w,text='hello',client='a'*32):
        result=self.service.send(w['id'],text,client);return result['turns'][-1]['id']
    def final(self,w,turn,text='final'):
        self.service.receive({'type':'turn_result','session_key':w['session_key'],'reply_ctx':turn,'status':'completed','final_text':text,'boot_id':'boot'})
        self.service.bridge.sessions[w['session_key']]['busy']=False
    def test_stable_notification_window_identity_never_creates_a_second_session(self):
        identity='f'*32
        first=self.service.create('通知后续',identity=identity)
        second=self.service.create('通知后续',identity=identity)
        self.assertEqual(first['window']['id'],second['window']['id'])
        self.assertEqual(len(self.service.bridge.sessions),1)
        self.assertEqual(len(self.service.listing()['windows']),1)
        self.service.archive(identity)
        with self.assertRaises(WindowConflict):self.service.create('通知后续',identity=identity)

    def test_ambiguous_notification_window_creation_reuses_the_original_record(self):
        identity='e'*32
        original=self.service.bridge.rest
        self.service.bridge.rest=Mock(side_effect=BridgeUnavailable('timeout'))
        with self.assertRaises(BridgeUnavailable):self.service.create('通知后续',identity=identity)
        self.service.bridge.rest=original
        self.assertEqual(self.service.create('通知后续',identity=identity)['window']['id'],identity)
        self.assertEqual(len(self.service.listing()['windows']),1)

    def test_three_parallel_windows_route_by_key_and_keep_independent_history(self):
        ws=[self.window() for _ in range(3)];turns=[self.submit(w,'task '+str(i)) for i,w in enumerate(ws)]
        self.assertEqual(len(set(w['session_key'] for w in ws)),3)
        self.assertTrue(all(self.service.bridge.sessions[w['session_key']]['busy'] for w in ws))
        for i in [2,0,1]:self.final(ws[i],turns[i],'answer '+str(i))
        for i,w in enumerate(ws):
            snap=self.service.snapshot(w['id']);self.assertEqual(snap['messages'][-1]['text'],'answer '+str(i));self.assertEqual(snap['pushes'],[])
    def test_client_id_dedup_and_same_window_busy_guard(self):
        w=self.window();self.submit(w);self.submit(w)
        self.assertEqual(len(self.service.bridge.sent),1)
        with self.assertRaises(WindowConflict):self.submit(w,client='b'*32)
        with self.assertRaises(WindowConflict):self.submit(w,'different')
    def test_disconnect_does_not_send_or_resend_uncertain_work(self):
        w=self.window();self.service.bridge.connected=False
        with self.assertRaises(BridgeUnavailable):self.submit(w)
        self.assertEqual(self.service.snapshot(w['id'])['turns'],[])
        self.service.bridge.connected=True;self.service.bridge.send=Mock(side_effect=OSError())
        with self.assertRaises(BridgeUnavailable):self.submit(w)
        self.service.send(w['id'],'hello','a'*32)
        self.assertEqual(self.service.bridge.send.call_count,1)
        self.assertEqual(self.service.snapshot(w['id'])['turns'][-1]['status'],'unknown')
    def test_no_push_until_authorized_and_one_final_per_turn(self):
        w=self.window();turn=self.submit(w)
        self.service.receive({'type':'reply','session_key':w['session_key'],'reply_ctx':turn,'content':'intermediate'})
        self.final(w,turn);self.service.queue_push(w['id'],turn,automatic=True)
        with self.store.connect() as db:self.assertEqual(db.execute('SELECT COUNT(*) FROM message_intents').fetchone()[0],0)
        first=self.service.queue_push(w['id'],turn);second=self.service.queue_push(w['id'],turn)
        self.assertEqual(first['message_id'],second['message_id'])
        self.final(w,turn,'duplicate')
        self.assertEqual(self.service.snapshot(w['id'])['messages'][-1]['text'],'final')
    def test_auto_push_and_quiet_then_urgent_promotes_same_delivery(self):
        w=self.window();self.service.update(w['id'],{'push_mode':'auto'});turn=self.submit(w);self.final(w,turn,'# Title\n**result**')
        self.service.queue_push(w['id'],turn,automatic=True)
        from reminder_core.settings import now
        import datetime as dt
        communication=communications(self.store,lambda:(dt.datetime.fromisoformat(now())+dt.timedelta(days=1)).isoformat());deliveries=[]
        from core.contracts import DeliveryReceipt
        sender=lambda row:(deliveries.append(row) or DeliveryReceipt('feishu','receipt'))
        delivery=DeliveryService(communication,{'feishu':sender});delivery.flush('feishu',quiet=True)
        self.assertFalse(deliveries)
        self.assertEqual(self.service.snapshot(w['id'])['pushes'][0]['status'],'quiet')
        self.service.queue_push(w['id'],turn,urgent=True);delivery.flush('feishu',quiet=True)
        self.assertEqual(len(deliveries),1)
        metadata=json.loads(deliveries[0]['metadata']);self.assertEqual(metadata['window_id'],w['id']);self.assertTrue(metadata['urgent']);self.assertNotIn('**',deliveries[0]['text'])
        self.service.queue_push(w['id'],turn,urgent=True);delivery.flush('feishu',quiet=True);self.assertEqual(len(deliveries),1)
    def test_stale_permission_and_permission_callback_binding(self):
        w=self.window();turn=self.submit(w);self.service.bridge.permission={'request_id':'current','tool':'Bash','input':'pwd','is_question':False}
        self.service.reconcile(w['id'])
        with self.assertRaises(WindowConflict):self.service.resolve(w['id'],'old','perm:allow')
        self.service.resolve(w['id'],'current','perm:deny');last=self.service.bridge.sent[-1]
        self.assertEqual(last['request_id'],'current');self.assertEqual(last['reply_ctx'],turn)
    def test_archive_preserves_history_and_rejects_busy(self):
        w=self.window();turn=self.submit(w)
        with self.assertRaises(WindowConflict):self.service.archive(w['id'])
        self.final(w,turn);self.service.archive(w['id'])
        self.assertEqual(self.service.listing()['windows'],[])
        self.assertEqual(self.service.listing(True)['windows'][0]['id'],w['id'])
        self.assertEqual(self.service.snapshot(w['id'])['messages'][-1]['text'],'final')
        with self.assertRaises(ValueError):self.service.update(w['id'],{'title':'changed'})
    def test_stop_targets_only_its_window_and_preserves_other_execution(self):
        first,second=self.window(),self.window();turn=self.submit(first);self.submit(second)
        self.assertEqual(self.service.stop(first['id']),{'stopping':True})
        command=self.service.bridge.sent[-1]
        self.assertEqual(command['content'],'/stop');self.assertEqual(command['session_key'],first['session_key'])
        self.assertEqual(command['reply_ctx'],turn)
        self.assertEqual(self.service.snapshot(first['id'])['turns'][-1]['status'],'stopping')
        self.assertTrue(self.service.bridge.sessions[second['session_key']]['busy'])
        self.service.reconcile(first['id'])
        self.assertEqual(self.service.snapshot(first['id'])['turns'][-1]['status'],'stopped')
        self.assertEqual(self.service.snapshot(second['id'])['messages'][0]['text'],'hello')
    def test_restart_restores_list_history_and_session_mapping(self):
        w=self.window();turn=self.submit(w);self.final(w,turn)
        restarted=LocalWindows(self.store,FakeBridge,start=False);self.addCleanup(restarted.close)
        self.assertEqual(restarted.snapshot(w['id'])['window']['session_id'],w['session_id'])
        self.assertEqual(restarted.snapshot(w['id'])['messages'][-1]['text'],'final')
    def test_restore_preserves_original_context_and_allows_continuing(self):
        w=self.window();turn=self.submit(w);self.final(w,turn)
        before=self.service.snapshot(w['id']);self.service.archive(w['id'])
        restored=self.service.restore(w['id'])
        self.assertFalse(restored['window']['archived'])
        for key in ('id','session_key','session_id','agent_session_id','title','push_mode'):
            self.assertEqual(restored['window'][key],before['window'][key])
        self.assertEqual(restored['messages'],before['messages'])
        self.assertEqual(len(self.service.bridge.sessions),1)
        self.assertEqual(len(self.service.bridge.sent),1)
        self.assertEqual(self.service.listing(True)['windows'],[])
        self.service.restore(w['id'])
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM local_window_events WHERE window_id=? AND kind='restored'",(w['id'],)).fetchone()[0],1)
        self.submit(w,'continue',client='b'*32)
        self.assertEqual(self.service.bridge.sent[-1]['session_key'],w['session_key'])

    def test_restore_does_not_replace_a_deleted_remote_session(self):
        w=self.window();self.service.archive(w['id'],delete_remote=True)
        with self.assertRaises(WindowConflict):self.service.restore(w['id'])
        self.assertTrue(self.service.snapshot(w['id'])['window']['archived'])
        self.assertEqual(self.service.bridge.sessions,{})

    def test_restore_while_disconnected_leaves_archive_unchanged(self):
        w=self.window();self.service.archive(w['id']);self.service.bridge.connected=False
        with self.assertRaises(BridgeUnavailable):self.service.restore(w['id'])
        self.assertTrue(self.service.snapshot(w['id'])['window']['archived'])
    def test_first_message_names_window_until_owner_renames_it(self):
        w=self.window();self.assertEqual(w['title'],'本地窗口 01');self.assertEqual(w['title_source'],'auto')
        snap=self.service.send(w['id'],'  帮我整理'+'很长'*40+'\n投递进展与面试安排  ','a'*32)
        self.assertTrue(snap['window']['title'].startswith('帮我整理'));self.assertEqual(snap['window']['title_source'],'auto')
        self.assertLessEqual(len(snap['window']['title']),40)
        self.final(w,snap['turns'][-1]['id'])
        snap=self.service.send(w['id'],'继续','b'*32)
        self.assertTrue(snap['window']['title'].startswith('帮我整理'))
        self.service.update(w['id'],{'title':'我的窗口'});self.final(w,snap['turns'][-1]['id'])
        snap=self.service.send(w['id'],'再继续','c'*32)
        self.assertEqual(snap['window']['title'],'我的窗口');self.assertEqual(snap['window']['title_source'],'custom')

    def test_creation_title_source_decides_whether_first_message_renames(self):
        custom=self.service.create('论文实验','custom')['window']
        self.assertEqual(self.service.send(custom['id'],'整理数据','a'*32)['window']['title'],'论文实验')
        legacy=self.service.create('投递进展')['window'];self.assertEqual(legacy['title_source'],'custom')
        default=self.service.create('新窗口')['window'];self.assertEqual(default['title_source'],'auto')

    def test_existing_windows_gain_title_source_and_default_names_when_migrated(self):
        w=self.window();self.service.update(w['id'],{'title':'功能验收 · 本地窗口'})
        old=self.service.create('新窗口')['window'];self.service.send(old['id'],'整理投递进展','a'*32)
        with self.store.connect() as db:
            db.execute("UPDATE local_windows SET title='新窗口' WHERE id=?",(old['id'],))
            db.execute('ALTER TABLE local_windows DROP COLUMN title_source')
        restarted=LocalWindows(self.store,FakeBridge,start=False);self.addCleanup(restarted.close)
        rows={row['title']:row['title_source'] for row in restarted.listing()['windows']}
        self.assertEqual(rows,{'功能验收 · 本地窗口':'custom','整理投递进展':'auto'})

    def test_foreign_session_and_foreign_reply_context_are_ignored(self):
        w=self.window();turn=self.submit(w)
        for key,ctx in [('web:foreign:other',turn),(w['session_key'],'b'*32)]:
            self.service.receive({'type':'turn_result','session_key':key,'reply_ctx':ctx,'status':'completed','final_text':'foreign'})
        self.assertEqual(self.service.snapshot(w['id'])['turns'][-1]['status'],'sending')

    def test_progress_is_one_card_and_survives_completion(self):
        w=self.window();turn=self.submit(w)
        def progress(kind,items):
            self.service.receive({'type':kind,'session_key':w['session_key'],'reply_ctx':turn,
                'preview_handle':turn,'content':'__cc_connect_progress_card_v1__:'+json.dumps({'version':2,'items':items})})
        progress('preview_start',[{'kind':'tool_use','tool':'Read','text':'README.md'}])
        items=[{'kind':'tool_use','tool':'Read','text':'README.md'},
               {'kind':'thinking','text':'private reasoning'},
               {'kind':'tool_result','tool':'Read','text':'file contents'}]
        progress('update_message',items)
        self.service.receive({'type':'delete_message','session_key':w['session_key'],'reply_ctx':turn})
        self.final(w,turn,'final answer')
        snap=self.service.snapshot(w['id']);cards=[m for m in snap['messages'] if m['type']=='progress']
        self.assertEqual(len(cards),1);self.assertEqual(cards[0]['progress']['state'],'completed')
        self.assertEqual([x['kind'] for x in cards[0]['progress']['items']],['tool_use','tool_result'])
        self.assertEqual(snap['messages'][-1]['text'],'final answer')
        self.assertNotIn('private reasoning',json.dumps(snap))

    def test_legacy_progress_moves_into_execution_card(self):
        w=self.window();turn=self.submit(w)
        self.service.receive({'type':'preview_start','session_key':w['session_key'],'reply_ctx':turn,
            'content':'⏳ **Progress**\n\n1. Read README.md'})
        snap=self.service.snapshot(w['id']);cards=[m for m in snap['messages'] if m['type']=='progress']
        self.assertEqual(len(cards),1);self.assertIn('README.md',cards[0]['progress']['items'][0]['text'])
        self.assertFalse(any(m['id'].startswith('preview:') for m in snap['messages']))

class LocalWindowHTTPTests(unittest.TestCase):
    def setUp(self):
        LocalWindowTests.setUp(self)
        from serve import Console
        self.server=Console(('127.0.0.1',0),self.store.path,'password',allow_local=True);self.server._local_windows=self.service
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.addCleanup(self.close_server)
    def close_server(self):self.server.shutdown();self.server.server_close();self.thread.join(2)
    def request(self,path,body=None,method=None,token=True,headers=None):
        conn=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=8)
        h={'Content-Type':'application/json',**({'X-Reminder-Token':self.server.token} if token else {}),**(headers or {})}
        conn.request(method or ('GET' if body is None else 'POST'),path,body=None if body is None else json.dumps(body),headers=h)
        r=conn.getresponse();raw=r.read();status=r.status;conn.close();return status,json.loads(raw)
    def test_http_auth_csrf_patch_and_no_secret_leak(self):
        code,data=self.request('/api/local-windows',{});self.assertEqual(code,201);identity=data['window']['id']
        self.assertNotIn('SECRET_MUST_NOT_LEAK',json.dumps(data))
        self.assertEqual(self.request('/api/local-windows/'+identity,{'title':'renamed'},'PATCH',token=False)[0],403)
        self.assertEqual(self.request('/api/local-windows/'+identity,{'title':'renamed'},'PATCH',headers={'Origin':'https://evil.test'})[0],403)
        self.assertEqual(self.request('/api/local-windows/'+identity,{'title':'renamed'},'PATCH')[1]['window']['title'],'renamed')
        self.assertEqual(self.request('/api/local-windows',headers={'Host':'example.test'})[0],403)
    def test_login_retains_only_valid_local_window_destination(self):
        self.server.allow_local=False
        identity='c'*32
        def request(method,path,body=None):
            conn=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=5)
            conn.request(method,path,body,{'Content-Type':'application/x-www-form-urlencoded'})
            result=conn.getresponse();out=(result.status,result.getheader('Location'),result.read());conn.close();return out
        self.assertEqual(request('GET','/?view=local-windows&window='+identity)[1],'/login?window='+identity)
        self.assertIn(('name="window" value="'+identity+'"').encode(),request('GET','/login?window='+identity)[2])
        self.assertEqual(request('POST','/login','password=password&window='+identity)[1],'/?view=local-windows&window='+identity)
        self.assertEqual(request('POST','/login','password=password&window=https%3A%2F%2Fevil.test')[1],'/')
    def test_restore_endpoint_requires_owner_token_and_preserves_session(self):
        _,snapshot=self.request('/api/local-windows',{});identity=snapshot['window']['id']
        path='/api/local-windows/'+identity
        self.assertEqual(self.request(path+'/archive',{})[0],200)
        self.assertEqual(self.request(path+'/restore',{},token=False)[0],403)
        self.assertEqual(self.request(path+'/restore',{},headers={'Origin':'https://evil.test'})[0],403)
        self.assertEqual(self.request(path+'/restore',{'other':True})[0],400)
        code,restored=self.request(path+'/restore',{})
        self.assertEqual(code,200);self.assertFalse(restored['window']['archived'])
        self.assertEqual(restored['window']['session_id'],snapshot['window']['session_id'])
        self.assertEqual(self.request(path+'/restore',{})[0],200)
        self.assertEqual(self.request('/api/local-windows/'+'0'*32+'/restore',{})[0],400)
    def test_feature_off_preserves_agents_and_disables_local_api(self):
        self.service.enabled=False
        self.assertFalse(self.request('/api/local-windows')[1]['enabled'])
        self.assertEqual(self.request('/api/local-windows',{})[0],409)
        agents=self.request('/api/agents')[1]['agents'];self.assertNotIn('bailong',[x['id'] for x in agents]);self.assertIn('daxiaojie',[x['id'] for x in agents])

    def test_history_route_pages_and_rejects_invalid_cursors(self):
        window=LocalWindowTests.window(self)
        for index in range(3):
            turn=LocalWindowTests.submit(self,window,client=('%032x' % (index+1)));LocalWindowTests.final(self,window,turn)
        path='/api/local-windows/'+window['id']+'/messages'
        code,page=self.request(path+'?limit=2')
        self.assertEqual(code,200);self.assertEqual(len(page['turns']),2);self.assertTrue(page['has_older'])
        self.assertEqual(len(self.request(path+'?before='+str(page['before']))[1]['turns']),1)
        query='?after='+str(page['cursor'])+'&start='+str(page['turns'][0]['position'])+'&revision='+page['revision']
        self.assertTrue(self.request(path+query)[1]['unchanged'])
        for query in ('?limit=0','?limit=101','?before=-1','?after=oops','?after=1&before=2','?revision=bad','?limit=2&limit=3'):
            with self.subTest(query=query):self.assertEqual(self.request(path+query)[0],400)

if __name__=='__main__':unittest.main()
