"""Keep agent rules and structured facts intact under large client prompts."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import context
from core.reasoning import ContextReasoner, compose_system


class ContextBudgetTests(unittest.TestCase):
    def test_large_native_prompt_preserves_owned_context_and_original_request(self):
        original={'system':'原版人设'*15000,'messages':[{'role':'user','content':'交了'}]}
        observed=[]
        ContextReasoner(lambda:'OWNED RULES\n{"items":[]}',lambda body,tools:observed.append(body)).generate(original)
        prepared=observed[0]
        self.assertLessEqual(len(prepared['system']),35000)
        self.assertTrue(prepared['system'].endswith('OWNED RULES\n{"items":[]}'))
        self.assertEqual(original['system'],'原版人设'*15000)
        self.assertIs(prepared['messages'],original['messages'])
        self.assertEqual(compose_system(prepared['system'],''),prepared['system'])

    def test_large_snapshot_is_valid_json_with_explicit_omissions(self):
        facts={'items':[{'item_id':str(i),'text':'旧材料'*3000} for i in range(30)],
               'tasks':[{'id':'latest','status':'pending'}]}
        text=context.bounded_facts(facts,4000)
        self.assertLessEqual(len(text),4000)
        result=json.loads(text)
        self.assertGreater(result['_omitted_records']['items'],0)
        self.assertEqual(result['tasks'][0]['id'],'latest')
        self.assertEqual(len(facts['items']),30)

    def test_system_context_does_not_mutate_snapshot_and_retains_rules(self):
        facts={'items':[],'runs':[{'result':json.dumps({'created':[]})}],'auto':[],
               'tasks':[],'notices':[],'reminders':[]}
        before=json.dumps(facts)
        with patch.object(context,'snapshot',return_value=facts),patch.object(context,'memory',return_value={'name':'小鱼','user_name':'你','notes':'偏好'*3000}):
            prompt=context.system_context()
        self.assertEqual(json.dumps(facts),before)
        self.assertTrue(prompt.startswith(context.PERSONA))
        self.assertLess(len(prompt),28000)
        self.assertEqual(json.loads(prompt[prompt.rfind('\n')+1:])['runs'][0]['result_summary'],{'created':[]})

    def test_daily_context_does_not_automatically_load_notification_results(self):
        with patch.object(context,'snapshot',side_effect=AssertionError('must fetch on demand')):
            prompt=context.system_context(include_workbench=False)
        self.assertIn('通知与日常聊天分开保存',prompt)
        self.assertNotIn('recent_desktop_speech',json.loads(prompt.rsplit('\n',1)[1]))


if __name__=='__main__':unittest.main()
