"""Card replies stay out of daily memory and reach the intended task."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from store import Store
from app.application import Application
from reminder_core.repository import TaskRepository
from reminder_core.task_service import TaskService
from reminder_core.autocontinue import AutoContinue, task_feedback, turn_prompt
from reminder_core.execution.service import ExecutionService
from core.contracts import InvocationContext, MessageIntent
from core.infrastructure.messaging_repository import communications
from reminder_core.notifier import NotificationDispatcher
from reminder_core.contracts import Receipt
from reminder_core.settings import now


class CardConversationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = Store(self.root/'test.sqlite3')
        self.repo = TaskRepository(self.store)
        self.auto = AutoContinue(self.store)
        self.app = Application(self.store, self.repo, TaskService(self.repo), self.auto, ExecutionService(self.store))
        self.addCleanup(self.app.close)
        self.requests = []

    def model(self, body, tools):
        self.requests.append((body, tools))
        return {'content':[{'type':'text','text':'已经记录。'}]}

    def test_isolated_replies_have_separate_history_and_no_personal_history_tools(self):
        self.app.conversations.record(InvocationContext('fish',request_id='daily',conversation_id='fish:owner'), 'user', '日常秘密')
        first = {'root_id':'om_first','kind':'reminder','text':'提醒正文'}
        second = {'root_id':'om_second','kind':'query','text':'查询正文'}
        self.app.card_chat(first,'第一张卡回复','om_answer1',self.model)
        self.app.card_chat(second,'第二张卡回复','om_answer2',self.model)
        self.app.card_chat(first,'继续追问第一张','om_answer3',self.model)
        request, tools = self.requests[-1]
        self.assertIn('第一张卡回复',json.dumps(request,ensure_ascii=False))
        self.assertNotIn('第二张卡回复',json.dumps(request,ensure_ascii=False))
        self.assertNotIn('日常秘密',json.dumps(request,ensure_ascii=False))
        self.assertFalse({'search_conversations','read_conversation'} & {t['name'] for t in tools})
        self.assertEqual(self.app.conversations.messages('fish:owner'),[{'role':'user','content':'日常秘密'}])

    def test_task_feedback_is_original_user_text_and_only_for_its_task(self):
        task = self.auto.create({'title':'实验','prompt':'原目标','cwd':str(self.root)})
        route = {'root_id':'om_task','kind':'feedback','task_id':task['id'],'run_id':'auto:turn','text':'上一批结束'}
        self.app.card_chat(route,'先验证流程\n不要改成正式结论','om_taskanswer',self.model)
        feedback = task_feedback(self.store,task['id'])
        self.assertEqual(feedback[0]['user_text'],'先验证流程\n不要改成正式结论')
        self.assertEqual(task_feedback(self.store,'other'),[])
        task = dict(task,rounds=1,user_feedback=feedback)
        prompt = turn_prompt(task)
        self.assertIn('不要改成正式结论',prompt)
        self.assertNotIn('已经记录。',prompt)
        self.assertEqual(self.auto.get(task['id'])['status'],'paused')
        self.assertEqual(self.app.conversations.messages('fish:owner'),[])

    def test_task_tool_cannot_start_another_task(self):
        task = self.auto.create({'title':'实验','prompt':'原目标','cwd':str(self.root)})
        route = {'root_id':'om_task','kind':'feedback','task_id':task['id'],'run_id':'auto:turn'}
        calls=[]
        def model(body,tools):
            calls.append(body)
            if len(calls)==1:
                return {'content':[{'type':'tool_use','id':'wrong','name':'start_agent_task','input':{'task_id':'other'}}]}
            return {'content':[{'type':'text','text':'已经启动。'}]}
        result=self.app.card_chat(route,'继续本任务','om_wrong',model)
        self.assertIn('只能启动本卡片',result['content'][0]['text'])
        self.assertEqual(self.auto.get(task['id'])['status'],'paused')

    def test_notification_dispatch_preserves_typed_card_metadata(self):
        communication=communications(self.store,now)
        communication.publish(MessageIntent('proactive','proactive','小鱼来找你聊聊','随便聊聊',('feishu',)))
        class Sender:
            def resolve_self(inner):return 'oc_self'
            def send(inner,notification):
                self.assertEqual(notification.metadata['kind'],'proactive')
                self.assertEqual(notification.metadata['title'],'小鱼来找你聊聊')
                return Receipt('om_sent','oc_self')
        self.assertEqual(len(NotificationDispatcher(self.repo,Sender(),quiet=lambda:False).flush()['sent']),1)

    def test_query_result_card_uses_the_payload_outcome_not_runtime_success(self):
        task = self.app.create_task({'title':'德邦基金校招','question':'有成都岗位吗',
                                     'sources':['https://www.dbfund.com.cn/'],'action':'query',
                                     'notify':True,'request_key':'query:one'})
        run_id = 'work:run-one'
        with self.store.connect() as db:
            db.execute('INSERT INTO runtime_runs(id,backend,task_id,status,result,started_at) '
                       "VALUES(?,?,?,?,?,?)",
                       (run_id, 'query', task['id'], 'completed',
                        json.dumps({'status': 'uncertain', 'summary': '首页没有岗位信息'},
                                   ensure_ascii=False), now()))
        communication = communications(self.store, now)
        communication.publish(MessageIntent('result:one', 'feedback', '德邦基金校招',
                                            '【德邦基金校招】\n暂不能确认\n首页没有岗位信息',
                                            ('feishu',), run_id=run_id, task_id=task['id']))
        seen = {}
        class Sender:
            def resolve_self(inner): return 'oc_self'
            def send(inner, notification):
                seen.update(notification.metadata)
                return Receipt('om_sent', 'oc_self')
        NotificationDispatcher(self.repo, Sender(), quiet=lambda: False).flush()
        self.assertEqual(seen['card_type'], 'query')
        self.assertEqual(seen['outcome'], 'uncertain')


if __name__=='__main__':unittest.main()
