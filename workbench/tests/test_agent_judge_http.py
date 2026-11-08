"""The authenticated web answer fallback uses the same persisted question owner."""
import http.client
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parents[2])]
from serve import Console
from reminder_core.agent_judge import JudgeController


class JudgeHttpTests(unittest.TestCase):
    def test_answer_endpoint_requires_auth_and_resumes_only_its_question(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            server = Console(('127.0.0.1', 0), base/'test.sqlite3', 'test-password', allow_local=True)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                launch = Mock()
                server.application.launch_auto = launch
                server.application.can_execute = lambda: True
                task = server.auto.create({'title':'HTTP问题','prompt':'原始目标','cwd':str(base),'max_rounds':1})
                server.auto.start(task['id'])
                turn = server.auto.begin_turn(task['id'])
                server.auto.finish_turn(task['id'], turn, result='需要用户选择')
                value = {'decision':'ask_user','summary':'需要确定格式','next_prompt':'','question':'选择哪种格式？',
                         'options':['保留','修改'],'recommendation':'保留','evidence':[]}
                JudgeController(server.auto, lambda *a: (value, {})).review(task['id'])
                question_id = server.auto.get(task['id'])['judge_question_id']
                body = {'task_id':task['id'],'question_id':question_id,'text':'选 B','request_key':'http-answer-1'}
                def post(payload, headers=None):
                    connection = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=5)
                    try:
                        connection.request('POST','/api/auto/answer',json.dumps(payload),{'Content-Type':'application/json',**(headers or {})})
                        response = connection.getresponse()
                        return response.status, json.loads(response.read())
                    finally:
                        connection.close()
                self.assertEqual(post(body)[0],403)
                auth = {'X-Reminder-Token':server.token}
                self.assertEqual(post(body|{'question_id':'another-task-question'},auth)[0],400)
                self.assertEqual(server.auto.get(task['id'])['status'],'waiting_user')
                status, response = post(body,auth)
                self.assertEqual(status,200)
                self.assertTrue(response['answer']['accepted'])
                self.assertEqual(response['answer']['rounds_remaining'], 0)
                self.assertIn('不会再启动执行', response['content'][0]['text'])
                self.assertEqual(server.auto.get(task['id'])['judge_state'],'pending')
                self.assertEqual(server.auto.get(task['id'])['rounds'],1)
                launch.assert_called_once()
                self.assertEqual(post(body,auth)[0],200)
                self.assertEqual(len(server.auto.detail(task['id'])['questions']),1)
                self.assertEqual(server.application.conversations.messages('fish:owner'),[])
            finally:
                server.shutdown(); server.server_close();thread.join(2)


if __name__=='__main__':unittest.main()
