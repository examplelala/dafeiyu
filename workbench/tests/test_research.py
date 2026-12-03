"""Offline lifecycle acceptance; all databases, reports and deliveries are isolated."""
import datetime as dt
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parents[2])]
from store import Store
from reminder_core.autocontinue import AutoContinue, kick_auto, run_loop, turn_prompt, claude_command
from reminder_core.agent_judge import JudgeController, review_snapshot, invoke_judge
from reminder_core.research import create, expire_in
from reminder_core.settings import TZ, now
from reminder_core.repository import TaskRepository
from reminder_core.task_service import TaskService
from reminder_core.worker import Worker
from reminder_core.execution.service import ExecutionService
from app.application import Application
from app.assistant_tools import invoke, schemas
from core.communication import DeliveryService
from core.infrastructure.messaging_repository import communications
from core.contracts import DeliveryReceipt


def at(minutes):
    return (dt.datetime.now(TZ) + dt.timedelta(minutes=minutes)).isoformat(timespec='seconds')


def decision(action='continue', **fields):
    return {'decision': action, 'summary': '已核对本轮资料。',
            'next_prompt': '继续收集缺失的官方资料并更新报告。' if action in ('continue','defer') else '',
            'question': '网站需要重新登录，请在原浏览器登录后回复已处理。' if action == 'ask_user' else '',
            'options': [], 'recommendation': '', 'evidence': [], 'resume_at': '', **fields}


class ResearchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = Store(self.root/'state.sqlite3')
        self.manager = AutoContinue(self.store)
        self.repo = TaskRepository(self.store)
        self.launch = Mock()
        self.app = Application(self.store, self.repo, TaskService(self.repo), self.manager,
                               ExecutionService(self.store), launch_auto=self.launch)
        self.addCleanup(self.app.close)

    def body(self, **extra):
        return {'title':'准备笔试资料','question':'只收集授权资料并生成报告，缺登录时询问。',
                'request_key':'research-one', **extra}

    def task(self, **extra):
        return create(self.manager, self.body(**extra))

    def finished(self, **extra):
        task = self.task(**extra)
        turn = self.manager.begin_turn(task['id'])
        self.assertIsNotNone(turn)
        report = Path(task['cwd'])/task['research_report_file']
        report.write_text('# 笔试资料\n核实来源：https://example.com/notice\n已确认考试范围，未确认往年题目。', encoding='utf-8')
        self.manager.finish_turn(task['id'], turn, result='已保存报告，具体内容与来源见文件。')
        return self.manager.get(task['id'])

    def review(self, task, value):
        return JudgeController(self.manager, lambda *args:(value, {'model':'offline-review','cost_usd':0})).review(task['id'])

    def test_future_query_is_durable_and_never_spawns_or_begins_early(self):
        body = self.body(execute_at=at(60), deliver_at=at(120))
        task = self.app.create_research(body)
        self.launch.assert_not_called()
        self.assertEqual(task['task_kind'], 'research')
        self.assertIsNone(self.manager.begin_turn(task['id']))
        with patch('reminder_core.autocontinue.subprocess.Popen') as spawn:
            self.assertIsNone(kick_auto(self.manager, task['id']))
            spawn.assert_not_called()
        self.assertEqual(AutoContinue(self.store).get(task['id'])['next_at'], body['execute_at'])

    def test_replayed_creation_does_not_duplicate_or_change_original_schedule(self):
        task = self.task()
        with patch('reminder_core.research.dt.datetime') as clock:
            clock.now.return_value = dt.datetime.now(TZ) + dt.timedelta(days=2)
            replay = create(self.manager, self.body())
        self.assertEqual(replay['id'], task['id'])
        self.assertEqual(len(self.manager.snapshot()['tasks']), 1)
        with self.assertRaisesRegex(ValueError, '不同'):
            create(self.manager, self.body(question='不同目标'))

    def test_deferral_saves_next_time_and_returns_without_sleep_or_new_budget(self):
        task = self.task(max_rounds=3)
        calls = []
        def execute(manager, current, turn):
            calls.append(current['session_id'])
            return {'result':'官方公告尚未发布，建议明天继续。'}
        due = at(60)
        with patch('reminder_core.autocontinue.time.sleep', side_effect=AssertionError('must not idle')):
            run_loop(self.manager, task['id'], execute, lambda *a:(decision('defer', resume_at=due), {}))
        saved = self.manager.get(task['id'])
        self.assertEqual((saved['rounds'], saved['max_rounds'], saved['next_at']), (1,3,due))
        self.assertEqual(calls, [task['session_id']])
        self.assertEqual(self.manager.detail(task['id'])['reviews'][0]['resume_at'], due)
        with patch('reminder_core.autocontinue.time.sleep', side_effect=AssertionError('must return')):
            run_loop(self.manager, task['id'], Mock(side_effect=AssertionError('early execution')))
        self.assertEqual(self.manager.get(task['id'])['rounds'],1)

    def test_deferral_cannot_bypass_round_limit_or_deadline(self):
        task = self.finished(max_rounds=1)
        self.review(task, decision('defer', resume_at=at(60)))
        self.assertEqual(self.manager.get(task['id'])['finish_reason'], 'round_limit')
        task2 = create(self.manager, self.body(request_key='two', deadline=at(30)))
        turn = self.manager.begin_turn(task2['id'])
        self.manager.finish_turn(task2['id'],turn,result='仍需等待')
        self.review(task2, decision('defer', resume_at=at(60)))
        saved = self.manager.get(task2['id'])
        self.assertEqual(saved['status'],'paused')
        self.assertIn('截止', saved['error'])

    def test_login_question_resumes_through_judge_and_original_session(self):
        task = self.finished()
        self.review(task, decision('ask_user'))
        pending = self.manager.get(task['id'])
        self.assertEqual(pending['status'],'waiting_user')
        self.assertIsNone(self.manager.begin_turn(task['id']))
        self.app.answer_judge(task['id'],pending['judge_question_id'],'已登录，请验证后继续','web-login')
        resumed = self.manager.get(task['id'])
        self.assertEqual(resumed['session_id'], task['session_id'])
        self.assertEqual((resumed['rounds'],resumed['max_rounds'],resumed['judge_state']),(1,5,'pending'))
        snapshot = review_snapshot(self.manager,resumed)
        self.assertEqual(snapshot['answers'][0]['answer'],'已登录，请验证后继续')
        self.review(resumed,decision(next_prompt='先验证网站登录态，再读取缺失资料。'))
        self.assertIn('先验证网站登录态',turn_prompt(self.manager.get(task['id'])))

    def test_report_is_published_once_and_delivery_waits_without_rerunning(self):
        due = at(60)
        task = self.finished(deliver_at=due)
        self.review(task,decision('complete',evidence=['file:'+task['research_report_file']]))
        saved = self.manager.get(task['id'])
        self.assertEqual(saved['finish_reason'],'goal_completed')
        artifact = self.root/'chat-artifacts'/(saved['research_report_id']+'.json')
        self.assertIn('已确认考试范围', artifact.read_text(encoding='utf-8'))
        sends = []
        adapter = lambda row: sends.append(row) or DeliveryReceipt('feishu','offline-message','recipient')
        DeliveryService(communications(self.store,now),{'feishu':adapter}).flush('feishu')
        self.assertEqual(sends,[])
        late = at(61)
        service = DeliveryService(communications(self.store,lambda:late),{'feishu':adapter})
        service.flush('feishu'); service.flush('feishu')
        self.assertEqual(len(sends),1)
        self.assertIn('/artifacts/',sends[0]['text'])
        self.assertEqual(self.manager.get(task['id'])['rounds'],1)
        self.assertIsNone(self.review(saved,decision('complete',evidence=['file:'+task['research_report_file']])))

    def test_missing_report_cannot_be_announced_as_completed(self):
        task = self.finished()
        self.review(task,decision('complete',evidence=['turn:'+task['judge_last_turn']]))
        saved=self.manager.get(task['id'])
        self.assertEqual(saved['status'],'paused')
        self.assertEqual(saved['research_report_id'],'')

    def test_stop_cancels_future_delivery_and_late_question_cannot_restart(self):
        task=self.finished(deliver_at=at(60))
        self.review(task,decision('complete',evidence=['file:'+task['research_report_file']]))
        self.manager.stop(task['id'])
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM message_deliveries WHERE status='pending'").fetchone()[0],0)
        other=create(self.manager,self.body(request_key='other'))
        turn=self.manager.begin_turn(other['id']); self.manager.finish_turn(other['id'],turn,result='需要登录')
        self.review(other,decision('ask_user'))
        current=self.manager.get(other['id']); self.manager.stop(other['id'])
        self.app.answer_judge(other['id'],current['judge_question_id'],'已处理','late-answer')
        self.assertEqual(self.manager.get(other['id'])['status'],'paused')

    def test_deadline_stops_waiting_and_emits_one_notice(self):
        task=self.finished(deadline=at(30))
        self.review(task,decision('ask_user'))
        with self.store.connect() as db:
            self.assertTrue(expire_in(db,self.manager.get(task['id']),at(31)))
        with patch('reminder_core.autocontinue.subprocess.Popen') as spawn:
            self.assertIsNone(kick_auto(self.manager,task['id']))
            spawn.assert_not_called()
        self.assertEqual(self.manager.get(task['id'])['finish_reason'],'expired')

    def test_schema_and_executor_carry_research_scope(self):
        task=self.finished()
        captured=[]
        response={'structured_output':decision('defer',resume_at=at(60))}
        with patch('reminder_core.model_adapter.invoke_model',side_effect=lambda prompt,schema,*a,**k:captured.append((prompt,schema)) or json.dumps(response)):
            value,_=invoke_judge(review_snapshot(self.manager,task),task,self.store)
        self.assertIn('defer',captured[0][1]['properties']['decision']['enum'])
        self.assertIn('resume_at',captured[0][1]['required'])
        self.assertIn('验证恢复',captured[0][0])
        self.assertIn(task['research_report_file'],turn_prompt(task))
        self.assertIn('资料查询职责',turn_prompt(task))

    def test_new_skill_tool_and_normal_query_coexist(self):
        names={t['name'] for t in schemas(self.app)['tools']}
        self.assertTrue({'query_public','research_materials'} <= names)
        request={'tool':'research_materials','arguments':{'title':'整理资料','question':'查找已有材料并注明来源','execute_at':at(30)},'request_key':'skill-new','user_text':'半小时后整理这些资料'}
        first=invoke(self.app,request); replay=invoke(self.app,request)
        self.assertEqual(first['result']['id'],replay['result']['id'])
        normal=self.app.create_task({'title':'普通公告查询','action':'query','question':'是否发布','sources':['https://example.com'],'execute_at':at(60)})
        self.assertEqual(normal['action'],'query')
        self.assertNotIn('research',normal)

    def test_scan_can_schedule_research_without_changing_public_search(self):
        from reminder_core.followups import create as followups
        due=at(60)
        config=self.store.settings()
        config.update(notify_start_hour=0,notify_end_hour=24,horizon_hours=168)
        delivery=at(120)
        result=followups(TaskService(self.repo),[{'kind':'research','title':'整理资料','at':due,'deliver_at':delivery,'deadline':at(180),'question':'读取用户指定材料','sources':[str(self.root)]}],config,dt.datetime.now(TZ))
        self.assertEqual(len(result['created']),1,result)
        self.assertEqual(self.manager.get(result['created'][0]['task_id'])['task_kind'],'research')
        self.assertEqual(self.manager.get(result['created'][0]['task_id'])['research_deliver_at'],delivery)
        self.assertEqual(self.repo.rows('work_tasks'),[])

    def test_only_research_inherits_configured_mcp_and_adds_read_only_context(self):
        task=self.task()
        argv=claude_command(task,'fixture-claude')
        self.assertNotIn('--strict-mcp-config',argv)
        config=json.loads(argv[argv.index('--mcp-config')+1])
        self.assertEqual(set(config['mcpServers']),{'dafeiyu-research'})
        ordinary=self.manager.create({'title':'普通AI任务','prompt':'保持原设置','cwd':str(self.root)})
        self.assertIn('--strict-mcp-config',claude_command(ordinary,'fixture-claude'))

    def test_context_mcp_refuses_writes_before_calling_workbench(self):
        from research_context_mcp import respond
        runner=Mock()
        response=respond({'id':1,'method':'tools/call','params':{'name':'create_reminder','arguments':{}}},runner)
        self.assertIn('error',response)
        runner.assert_not_called()
        runner.return_value=Mock(returncode=0,stdout=json.dumps({'result':{'tasks':[]}}))
        response=respond({'id':2,'method':'tools/call','params':{'name':'read_tasks','arguments':{}}},runner)
        self.assertEqual(json.loads(response['result']['content'][0]['text']),{'tasks':[]})
        payload=json.loads(runner.call_args.kwargs['input'])
        self.assertEqual(payload['tool'],'read_tasks')

    def test_stopping_and_resuming_does_not_reset_research_round_allowance(self):
        task=self.finished(max_rounds=3)
        self.review(task,decision('defer',resume_at=at(60)))
        self.manager.stop(task['id'])
        resumed=self.manager.start(task['id'])
        self.assertEqual((resumed['rounds'],resumed['max_rounds']),(1,3))
        self.assertEqual(resumed['status'],'running')


if __name__=='__main__':
    unittest.main()
