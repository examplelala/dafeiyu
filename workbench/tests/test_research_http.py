"""Authenticated creation and visibility with an independent temporary database."""
import datetime as dt
import http.client
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock

sys.path[:0] = [str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parents[2])]
from serve import Console
from reminder_core.settings import TZ


class ResearchHttpTests(unittest.TestCase):
    def test_creation_is_authenticated_idempotent_visible_and_does_not_launch_early(self):
        with tempfile.TemporaryDirectory() as temporary:
            server=Console(('127.0.0.1',0),Path(temporary)/'test.sqlite3','fixture-password',allow_local=True)
            server.application.launch_auto=Mock()
            server.application.can_execute=lambda:True
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            try:
                def request(method,path,body=None,auth=False):
                    conn=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=5)
                    try:
                        headers={'Content-Type':'application/json'}
                        if auth:headers['X-Reminder-Token']=server.token
                        conn.request(method,path,json.dumps(body) if body is not None else None,headers)
                        response=conn.getresponse()
                        return response.status,json.loads(response.read())
                    finally:conn.close()
                body={'title':'明天准备资料','question':'综合指定材料并标明未确认信息',
                      'execute_at':(dt.datetime.now(TZ)+dt.timedelta(days=1)).isoformat(),
                      'request_key':'http-research'}
                self.assertEqual(request('POST','/api/research/create',body)[0],403)
                code,data=request('POST','/api/research/create',body,True)
                self.assertEqual(code,201)
                task=data['task']
                self.assertEqual(task['task_kind'],'research')
                self.assertEqual(request('POST','/api/research/create',body,True)[1]['task']['id'],task['id'])
                self.assertEqual(request('POST','/api/research/create',body|{'question':'不同目标'},True)[0],400)
                self.assertEqual(request('POST','/api/research/create',body|{'action':'query'},True)[0],400)
                server.application.launch_auto.assert_not_called()
                code,work=request('GET','/api/state?view=work')
                self.assertEqual(code,200)
                self.assertEqual([t['id'] for t in work['research_tasks']],[task['id']])
                self.assertEqual(work['task_view']['definitions'],[])
                code,detail=request('GET','/api/auto/'+task['id'])
                self.assertEqual(code,200)
                self.assertEqual(detail['task']['research_start_at'],task['research_start_at'])
                self.assertEqual(detail['turns'],[])
                large=body|{'request_key':'large-research','question':'资料范围与查询要求。'*1000}
                self.assertEqual(request('POST','/api/research/create',large,True)[0],201)
            finally:
                server.shutdown();server.server_close();thread.join(2)


if __name__=='__main__':unittest.main()
