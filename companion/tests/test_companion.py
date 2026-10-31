import datetime as dt,json,os
from pathlib import Path
import sqlite3,sys,tempfile,unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import common,context,events,model_proxy

class CompanionTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
  self.root=Path(self.temp.name)
  for target in ('common.DATA','events.DATA'):
   p=patch(target,self.root);p.start();self.addCleanup(p.stop)
  self.feed=events.EventFeed(self.root/'events.sqlite3')
 def data(self):return {'runs':[],'notices':[],'auto':[],'reminders':[],'tasks':[]}
 def test_memory_validation_and_persistence(self):
  common.save_memory({'name':'小蓝','notes':'请简洁地说话'})
  self.assertEqual(common.memory()['name'],'小蓝')
  with self.assertRaises(ValueError):common.save_memory({'name':''})
  with self.assertRaises(ValueError):common.save_memory({'apiKey':'no'})
 def test_context_describes_tool_backed_execution_without_denying_it(self):
  with patch.object(context,'snapshot',return_value=self.data()),patch.object(context,'memory',return_value=common.DEFAULT_MEMORY):
   text=context.system_context()
  self.assertIn('如果本次请求提供了业务工具',text)
  self.assertIn('只有在工具返回真实编号和状态后',text)
  self.assertNotIn('你无法通过这次聊天更改任务',text)
 def test_first_snapshot_no_historical_broadcast_then_once_per_new_result(self):
  data=self.data();data['runs']=[{'id':'old','status':'failed','task_id':'t','error':'old error','result':'{}'}]
  self.feed.observe(data);self.assertEqual(self.feed.rows(),[])
  data['runs'][0]['id']='new';self.feed.observe(data);self.feed.observe(data)
  self.assertEqual(len(self.feed.rows()),1)
  self.assertIn('没有完整完成',self.feed.rows()[0]['text'])
 def test_notification_submission_is_not_described_as_read_or_delivered(self):
  data=self.data();self.feed.observe(data|{'tasks':[{'id':'seed'}]})
  # A real baseline cursor is required before new event observation.
  with self.feed.connect() as db:db.execute("INSERT INTO cursors VALUES('baseline','1')")
  data['notices']=[{'id':'one','status':'sent'}];self.feed.observe(data)
  text=self.feed.rows()[0]['text'];self.assertIn('提交给飞书',text);self.assertNotIn('已读',text)
 def test_one_due_reminder_once(self):
  data=self.data();data['reminders']=[{'id':'r','title':'预约考点','status':'scheduled','notify_at':common.stamp()}]
  self.feed.observe(data);self.feed.observe(data);self.assertEqual(len(self.feed.rows()),1)
 def test_sse_has_all_required_lifecycle_events(self):
  result={'id':'m','model':'test','content':[{'type':'text','text':'在的。'}],'usage':{'input_tokens':1,'output_tokens':2}}
  stream=model_proxy.anthropic_stream(result).decode()
  for name in ('message_start','content_block_start','content_block_delta','content_block_stop','message_delta','message_stop'):self.assertIn('event: '+name,stream)
  self.assertIn('在的。',stream)
 def test_proxy_adds_context_preserves_original_history_and_hides_real_key(self):
  work=self.root/'work';work.mkdir();(work/'manager.key').write_text('upstream-private')
  response={'content':[{'type':'text','text':'好呀。'}]}
  with patch('model_proxy.WORKBENCH',work),patch('model_proxy.settings',return_value={'model':'cn:first','fallback_enabled':True,'fallback_models':['cn:second']}),patch('model_proxy.system_context',return_value='真实任务摘要'),patch('model_proxy.request',return_value=response) as req:
   result=model_proxy.generate({'messages':[{'role':'user','content':'现在进展如何'}],'system':'小鱼人设','stream':True})
   sent=req.call_args.args[1]
   self.assertEqual(sent['messages'][0]['content'],'现在进展如何')
   self.assertIn('真实任务摘要',sent['system']);self.assertIn('小鱼人设',sent['system'])
   self.assertFalse(sent['stream']);self.assertNotIn('upstream-private',json.dumps(sent))
   self.assertEqual(result,response)
 def test_proxy_network_failure_does_not_cycle_models_on_same_disconnected_gateway(self):
  import urllib.error
  work=self.root/'work';work.mkdir();(work/'manager.key').write_text('secret')
  with patch('model_proxy.WORKBENCH',work),patch('model_proxy.settings',return_value={'model':'a','fallback_models':['b']}),patch('model_proxy.system_context',return_value='facts'),patch('model_proxy.request',side_effect=urllib.error.URLError(ConnectionRefusedError())) as req:
   with self.assertRaises(model_proxy.GatewayError):model_proxy.generate({'messages':[]})
   self.assertEqual(req.call_count,1)

if __name__=='__main__':unittest.main()
