import datetime as dt
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import common
import events
from core.infrastructure.local_store import LocalStore
from core.infrastructure.messaging_repository import communications
from core.communication import DeliveryService
from core.contracts import MessageIntent, DeliveryReceipt


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.base=Path(self.temp.name)
        patcher=patch('events.DATA',self.base);patcher.start();self.addCleanup(patcher.stop)
        self.messages=communications(LocalStore(self.base/'work.sqlite3'),common.stamp)
        self.pet=Mock()
        self.sends=[]
        def send(row):
            self.sends.append(row['id']);return DeliveryReceipt('feishu','om-receipt','oc-owner')
        self.platform=DeliveryService(self.messages,{'feishu':send})
        self.feed=events.EventFeed(self.base/'legacy.sqlite3',communications=self.messages,
            feishu_flush=lambda limit:self.platform.flush('feishu',limit))

    def test_hosted_feed_does_not_infer_run_results_from_snapshots(self):
        data={'tasks':[],'runs':[],'auto':[],'notices':[],'reminders':[]}
        self.feed.observe(data)
        self.feed.observe(dict(data,runs=[{'id':'fast','task_id':'t','status':'failed','error':'x','result':'{}'}]))
        self.assertEqual(self.messages.messages(),[])

    def test_desktop_failure_does_not_hide_feishu_receipt_or_repeat_it(self):
        self.messages.publish(MessageIntent('partial','feedback','结果','结果已经保存',('desktop','feishu','web')))
        self.pet.say.side_effect=TimeoutError('desktop unknown')
        self.assertTrue(self.feed.flush_one(self.pet))
        states={d['channel']:d['status'] for d in self.messages.messages()[0]['deliveries']}
        self.assertEqual(states,{'desktop':'unknown','feishu':'sent','web':'stored'})
        self.assertFalse(self.feed.flush_one(self.pet))
        self.assertEqual(len(self.sends),1)

    def test_explicit_channel_selection_is_independent_of_title(self):
        self.feed.add('explicit','工作台有新通知','按明确渠道发送',kind='feedback',channels=('feishu',))
        self.assertTrue(self.feed.flush_one(self.pet))
        self.pet.say.assert_not_called()
        self.assertEqual(len(self.sends),1)

    def test_legacy_shown_is_not_fabricated_as_both_channels_success(self):
        with self.feed.connect() as db:
            db.execute("INSERT INTO events(id,title,text,url,created_at,state) VALUES('old','旧结果','旧内容','',?,'shown')",(common.stamp(),))
        rows=self.feed.rows()
        self.assertEqual(len(rows),1)
        self.assertEqual({d['status'] for d in rows[0]['deliveries']},{'unknown'})
        self.assertFalse(self.feed.flush_one(self.pet))
        self.assertEqual(self.sends,[])

    def test_precise_reminder_and_proactive_quiet_rules_remain_distinct(self):
        self.messages.publish(MessageIntent('remind','reminder','到点提醒','交表',('desktop','feishu')))
        (self.base/'preferences.json').write_text(json.dumps({'muted_until':'9999-01-01T00:00:00+08:00'}))
        self.feed.feishu_flush=lambda limit:self.platform.flush('feishu',limit,quiet=True)
        self.assertTrue(self.feed.flush_one(self.pet))
        self.pet.say.assert_not_called()
        self.assertEqual(len(self.sends),1)
        self.messages.publish(MessageIntent('chat','proactive','随口聊聊','你好',('desktop','feishu')))
        self.assertFalse(self.feed.flush_one(self.pet))
        self.assertEqual(len(self.sends),1)
        row=next(m for m in self.messages.messages() if m['kind']=='proactive')
        self.assertEqual({d['status'] for d in row['deliveries']},{'quiet'})


if __name__=='__main__':unittest.main()
