import datetime as dt,json,os
from pathlib import Path
import sqlite3,sys,tempfile,unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import common,events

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

if __name__=='__main__':unittest.main()
