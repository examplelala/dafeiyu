"""Actual HTTP contract with an isolated database and read-only previews."""
import http.client
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest

sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parents[2])]
from serve import Console


class InputHTTPTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.server=Console(('127.0.0.1',0),self.root/'http.sqlite3',allow_local=True)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.addCleanup(self.close)

    def close(self):
        self.server.shutdown();self.server.server_close();self.thread.join(2)

    def call(self,path,body=None,token=True):
        conn=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=10)
        try:
            headers={'Content-Type':'application/json'}
            if token: headers['X-Reminder-Token']=self.server.token
            conn.request('POST' if body is not None else 'GET',path,json.dumps(body) if body is not None else None,headers)
            response=conn.getresponse();raw=response.read()
            return response.status,json.loads(raw) if response.getheader('Content-Type','').startswith('application/json') else raw
        finally: conn.close()

    def test_create_preview_update_export_and_archive(self):
        path=self.root/'note.md';path.write_text('仅作为背景的资料',encoding='utf-8')
        body={'request_key':'create-example','spec':{'name':'参考笔记','connector':'local.files','parser':'text','purpose':'reference','selection':{'mode':'current'}},'binding':{'path':str(path)}}
        code,result=self.call('/api/inspection/sources',body);self.assertEqual(code,201,result)
        source=result['source']
        code,repeated=self.call('/api/inspection/sources',body);self.assertEqual(repeated['source']['id'],source['id'])
        code,accepted=self.call('/api/inspection/previews',{'request_key':'preview','source_id':source['id'],'source_revision':source['revision']})
        self.assertEqual(code,202,accepted)
        for _ in range(100):
            code,op=self.call('/api/inspection/operations/'+accepted['operation_id'])
            if op['status'] not in ('pending','running'):break
            time.sleep(.02)
        self.assertEqual(op['status'],'succeeded',op)
        self.assertEqual(op['result']['records'][0]['text'],'仅作为背景的资料')
        code,profile=self.call('/api/inspection/export');self.assertNotIn(str(path),json.dumps(profile))
        code,_=self.call('/api/inspection/sources/'+source['id']+'/update',{'spec':source['spec'],'expected_revision':99})
        self.assertEqual(code,409)
        code,_=self.call('/api/inspection/sources/'+source['id']+'/archive',{'expected_revision':source['revision']});self.assertEqual(code,200)
        self.assertEqual(self.call('/api/inspection/sources/'+source['id'])[0],404)
        self.assertTrue(path.exists())
        self.assertEqual(self.server.store.list_rows('items'),[])

    def test_auth_capabilities_unknown_fields_and_assets(self):
        code,state=self.call('/api/inspection/sources');self.assertEqual(code,200)
        self.assertEqual({c['category'] for c in state['connectors']},{'local','external','internal'})
        code,_=self.call('/api/inspection/sources',{},token=False);self.assertEqual(code,403)
        code,_=self.call('/api/inspection/sources',{'spec':{'name':'无效','connector':'unknown'}});self.assertEqual(code,400)
        for name in ('inspection-inputs.js','inspection-inputs.css'):
            self.assertEqual(self.call('/'+name)[0],200)

    def test_import_validation_is_atomic_and_builtin_cannot_be_removed(self):
        code,state=self.call('/api/inspection/sources');count=len(state['sources'])
        code,_=self.call('/api/inspection/import',{'profile':{'schema_version':2,'sources':[{'id':'new','spec':{'name':'bad','connector':'unknown'}}]}})
        self.assertEqual(code,400)
        self.assertEqual(len(self.call('/api/inspection/sources')[1]['sources']),count)
        code,_=self.call('/api/inspection/sources/internal-items/archive',{'expected_revision':1});self.assertEqual(code,409)


if __name__=='__main__':unittest.main()
