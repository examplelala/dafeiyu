import datetime as dt
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from store import Store
from reminder_core.settings import DEFAULTS,TZ,validate_settings
from reminder_core.model_fallback import ModelFallback,model_chain,can_fallback,cooldown_until
from reminder_core.autocontinue import AutoContinue,execute_with_fallback,execute_turn,claude_command,run_loop,MODEL
import sys
from reminder_core.model_adapter import invoke_model

SECOND='cn:glm-5.3-flash'
THIRD='cn:hy4-preview'

class TestModelFallback(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.base=Path(self.temp.name);self.store=Store(self.base/'data.sqlite3');self.manager=AutoContinue(self.store)
        self.task=self.manager.create({'title':'研究','prompt':'研究任务','cwd':str(self.base),'max_rounds':3,'judge_enabled':False})
        self.manager.start(self.task['id'])
        self.policy=ModelFallback(self.store)

    def begin(self):
        turn=self.manager.begin_turn(self.task['id']);return self.manager.get(self.task['id']),turn

    def test_configuration_order_prefix_and_switch(self):
        self.assertEqual(model_chain(self.store.settings()),[MODEL,SECOND,THIRD])
        self.assertEqual(model_chain(self.store.settings()|{'fallback_enabled':False}),[MODEL])
        for bad in ({'fallback_models':['glm-5.3-flash']},{'fallback_models':[SECOND,SECOND]}, {'fallback_models':'cn:x'}, {'fallback_enabled':'yes'}, {'fallback_models':[SECOND,THIRD,'cn:extra']}, {'model':SECOND}):
            with self.assertRaises(ValueError):self.store.save_settings(bad)
        self.store.save_settings({'model':THIRD,'fallback_models':[MODEL,SECOND]})
        self.assertEqual(model_chain(self.store.settings()),[THIRD,MODEL,SECOND])

    def test_only_infrastructure_failures_trigger_fallback(self):
        for error in ['API Error: 503 all accounts are temporarily unavailable','429 code 6004 频率限制','502 Bad Gateway','Model unavailable 11102','504 gateway timeout']:
            self.assertTrue(can_fallback(error),error)
        for error in ['401 invalid api key','403 permission denied','maximum budget exceeded','预算不足','JSON 格式错误','shell exited 1','Claude 实际模型与指定模型不一致：503-model']:
            self.assertFalse(can_fallback(error),error)

    def test_cooldown_persists_honors_reset_and_recovers(self):
        stamp=dt.datetime(2026,10,29,9,tzinfo=TZ)
        self.assertEqual(cooldown_until('6004 将在 2026-10-29 21:45:45 UTC+8 重置',stamp),dt.datetime(2026,10,29,21,45,45,tzinfo=TZ))
        self.assertEqual(cooldown_until('503',stamp),stamp+dt.timedelta(minutes=15))
        self.policy.defer(MODEL,'503')
        self.assertEqual(ModelFallback(self.store).ready([MODEL,SECOND]),[SECOND])
        with self.store.connect() as db:db.execute("UPDATE model_cooldowns SET until_at='2000-01-01T00:00:00+08:00'")
        self.assertEqual(self.policy.ready([MODEL,SECOND]),[MODEL,SECOND])
        self.policy.success(MODEL)
        self.assertFalse(self.policy.snapshot(self.store.settings())['cooldowns'])

    def test_primary_503_then_second_same_round_session_and_model_env(self):
        task,turn=self.begin();calls=[]
        def fake(manager,current,log_id):
            calls.append((current['selected_model'],current['session_id'],current['initialized'],log_id,claude_command(current,'claude')))
            manager.update(current['id'],initialized=1)
            return {'error':'503 all accounts are temporarily unavailable','cost':.01} if len(calls)==1 else {'result':'已推进','cost':.02}
        outcome=execute_with_fallback(self.manager,task,turn,fake)
        self.manager.finish_turn(task['id'],turn,**outcome)
        self.assertEqual([c[0] for c in calls],[MODEL,SECOND])
        self.assertEqual(calls[0][1],calls[1][1]);self.assertEqual(calls[1][2],1)
        self.assertNotEqual(calls[0][3],calls[1][3])
        self.assertEqual(outcome['model'],SECOND);self.assertAlmostEqual(outcome['cost'],.03)
        self.assertEqual(self.manager.get(task['id'])['rounds'],1)
        self.assertEqual(self.manager.get(task['id'])['model'],MODEL)
        self.assertEqual(self.manager.get(task['id'])['active_model'],SECOND)
        record=self.manager.snapshot()['turns'][0]
        self.assertEqual(record['model'],SECOND);self.assertEqual(len(record['model_attempts']),2)
        argv=calls[1][4];self.assertEqual(argv[argv.index('--model')+1],SECOND)
        overrides=json.loads(argv[argv.index('--settings')+1])['env']
        self.assertTrue(all(m==SECOND for m in overrides.values()))
        self.assertEqual(argv[-2:],['--resume',task['session_id']])
        # Next round skips the cooling primary.
        task,turn=self.begin();calls.clear()
        execute_with_fallback(self.manager,task,turn,lambda m,t,i:calls.append(t['selected_model']) or {'result':'继续'})
        self.assertEqual(calls,[SECOND])

    def test_third_level_and_disabled_fallback(self):
        task,turn=self.begin();calls=[]
        def fake(m,t,i):
            calls.append(t['selected_model']);return {'error':'429 rate limit'} if t['selected_model']!=THIRD else {'result':'done'}
        self.assertEqual(execute_with_fallback(self.manager,task,turn,fake)['model'],THIRD)
        self.assertEqual(calls,[MODEL,SECOND,THIRD])
        self.policy.success(MODEL);self.policy.success(SECOND)
        self.store.save_settings({'fallback_enabled':False});task,turn=self.begin();calls.clear()
        execute_with_fallback(self.manager,task,turn,fake)
        self.assertEqual(calls,[MODEL])

    def test_permission_or_stop_does_not_try_more_models(self):
        task,turn=self.begin();calls=[]
        outcome=execute_with_fallback(self.manager,task,turn,lambda m,t,i:calls.append(t['selected_model']) or {'error':'403 permission denied'})
        self.assertEqual(len(calls),1);self.assertEqual(outcome['error'],'403 permission denied')
        def stop(manager,current,log_id):
            calls.append(current['selected_model']);manager.stop(current['id']);return {'cancelled':True}
        calls.clear();self.assertTrue(execute_with_fallback(self.manager,task,turn,stop)['cancelled']);self.assertEqual(len(calls),1)

    def test_all_models_cooling_waits_without_starting_round(self):
        for model in [MODEL,SECOND,THIRD]:self.policy.defer(model,'503')
        def stop_on_wait(_seconds):self.manager.stop(self.task['id'])
        with patch('reminder_core.autocontinue.time.sleep',side_effect=stop_on_wait),patch('reminder_core.autocontinue.execute_turn') as execute:
            run_loop(self.manager,self.task['id'])
        execute.assert_not_called()
        self.assertEqual(self.manager.get(self.task['id'])['rounds'],0)
        self.assertEqual(self.manager.snapshot()['turns'],[])

    def test_budget_is_shared_across_fallback_attempts(self):
        task,turn=self.begin();budgets=[]
        def fake(m,t,i):
            budgets.append(t['budget_usd']);return {'error':'503','cost':2.99} if len(budgets)==1 else {'result':'ok','cost':.01}
        outcome=execute_with_fallback(self.manager,task,turn,fake)
        self.assertEqual(budgets,[3,.01]);self.assertAlmostEqual(outcome['cost'],3)
        self.policy.success(MODEL);task,turn=self.begin();calls=[]
        outcome=execute_with_fallback(self.manager,task,turn,lambda m,t,i:calls.append(t['selected_model']) or {'error':'503','cost':3})
        self.assertEqual(len(calls),1);self.assertIn('预算',outcome['error'])

    def test_query_and_scan_adapter_use_same_fallback_chain(self):
        calls=[]
        def fake(prompt,schema,config,use_default):
            calls.append(config)
            if len(calls)<3:return json.dumps({'subtype':'error','is_error':True,'result':'503 all accounts are temporarily unavailable','total_cost_usd':.1})
            return json.dumps({'subtype':'success','structured_output':{'ok':True},'total_cost_usd':.2})
        with patch('reminder_core.model_adapter.invoke_model_once',side_effect=fake):
            raw=invoke_model('prompt',{},self.store.settings(),store=self.store)
        result=json.loads(raw)
        self.assertEqual([c['model'] for c in calls],[MODEL,SECOND,THIRD])
        self.assertEqual([c['budget_usd'] for c in calls],[3,2.9,2.8])
        self.assertEqual(result['model_used'],THIRD);self.assertEqual(len(result['model_attempts']),3)
        self.assertAlmostEqual(result['total_cost_usd'],.4)

    def test_native_process_accepts_only_selected_backup_model(self):
        task,turn=self.begin();task['selected_model']=SECOND
        fake=self.base/'selected_model.py'
        fake.write_text("import sys,json\nsys.stdin.read()\nprint(json.dumps({'type':'system','subtype':'init','session_id':"+repr(task['session_id'])+",'model':"+repr(SECOND)+"}),flush=True)\nprint(json.dumps({'type':'result','subtype':'success','result':'ok','total_cost_usd':.01}),flush=True)\n",encoding='utf-8')
        with patch('reminder_core.autocontinue.claude_environment',return_value=os.environ.copy()),patch('reminder_core.autocontinue.claude_executable',return_value='unused'),patch('reminder_core.autocontinue.claude_command',return_value=[sys.executable,str(fake)]):
            result=execute_turn(self.manager,task,turn)
        self.assertEqual(result['result'],'ok');self.assertEqual(result['error'],'')
