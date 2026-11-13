import datetime as dt
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import speech
import events


class SpeechTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.home = self.root / 'home'
        (self.home / 'dsh-pet').mkdir(parents=True)
        (self.home / 'dsh-pet/main-config.jsonc').write_text(json.dumps({'pets': [{'id': 'main', 'display': 'desktop'}]}))
        for name, value in [('speech.DATA', self.root), ('speech.HOME', self.home), ('events.DATA', self.root)]:
            patcher = patch(name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.now = dt.datetime(2026, 10, 30, 10, tzinfo=speech.TZ).timestamp()
        self.rng = Mock()
        self.rng.uniform.side_effect = lambda a, b: (a + b) / 2
        self.generator = Mock(return_value={'content': [{'type': 'text', 'text': '我想找个角落打个滚，顺便陪你待一会儿。'}]})
        self.pet = Mock()
        self.feed = events.EventFeed(self.root / 'events.sqlite3')
        self.busy, self.last_user = False, 0
        self.idle = 90
        self.stop = threading.Event()
        self.speaker = speech.Speaker(self.pet, self.feed, self.stop,
            activity=lambda: (self.busy, self.last_user), clock=lambda: self.now,
            rng=self.rng, idle=lambda: self.idle, generator=self.generator)
        self.records = {'tasks': [], 'auto': []}

    def due(self):
        self.speaker.state['next_at'] = self.now - 1

    def finish(self):
        self.speaker.worker.join(timeout=2)
        self.assertFalse(self.speaker.worker.is_alive())

    def test_random_schedule_persists_across_restart_without_immediate_speech(self):
        self.assertEqual(self.rng.uniform.call_args.args, (1200, 3600))
        deadline = self.speaker.state['next_at']
        second = speech.Speaker(self.pet, self.feed, self.stop, clock=lambda: self.now, rng=self.rng)
        self.assertEqual(second.state['next_at'], deadline)
        self.speaker.poll(self.records)
        self.generator.assert_not_called()

    def test_restart_with_expired_deadline_schedules_a_new_random_opportunity(self):
        (self.root / 'speech-state.json').write_text(json.dumps({'next_at': self.now - 3600}))
        second = speech.Speaker(self.pet, self.feed, self.stop, clock=lambda: self.now, rng=self.rng)
        self.assertGreaterEqual(second.state['next_at'], self.now + 1200)

    def test_due_generates_and_delivers_through_event_feed_exactly_once(self):
        self.due()
        self.speaker.poll(self.records)
        self.finish()
        self.speaker.poll(self.records)
        self.assertEqual(self.generator.call_count, 1)
        self.assertEqual(len(self.feed.rows()), 1)
        self.assertTrue(self.feed.flush_one(self.pet))
        self.assertFalse(self.feed.flush_one(self.pet))
        self.pet.say.assert_called_once()

    def test_quiet_hidden_busy_active_typing_and_away_do_not_generate(self):
        for condition in ('quiet', 'hidden', 'busy', 'typing', 'away', 'recent-chat'):
            with self.subTest(condition=condition):
                (self.root / 'preferences.json').write_text(json.dumps({'muted_until': '9999-01-01T00:00:00+08:00' if condition == 'quiet' else ''}))
                (self.home / 'dsh-pet/main-config.jsonc').write_text(json.dumps({'pets': [{'id': 'main', 'display': 'web' if condition == 'hidden' else 'desktop'}]}))
                self.busy = condition == 'busy'
                self.idle = 0 if condition == 'typing' else 2000 if condition == 'away' else 90
                self.last_user = self.now if condition == 'recent-chat' else 0
                self.due()
                self.speaker.poll(self.records)
        self.generator.assert_not_called()

    def test_user_chat_or_notification_during_generation_discards_response(self):
        for source in ('chat', 'notification'):
            with self.subTest(source=source):
                self.last_user = 0
                self.due()
                self.speaker.poll(self.records)
                self.finish()
                if source == 'chat':
                    self.last_user = self.now
                else:
                    self.speaker.note()
                self.speaker.poll(self.records)
                self.assertEqual(self.feed.rows(), [])

    def prepare_response(self):
        self.due()
        self.speaker.poll(self.records)
        self.finish()

    def test_disabling_proactive_chat_discards_already_generated_response(self):
        self.prepare_response()
        (self.root / 'speech-policy.json').write_text(json.dumps({'enabled': False}))
        self.speaker.poll(self.records)
        self.assertEqual(self.feed.rows(), [])
        self.assertEqual(self.speaker.state.get('count', 0), 0)

    def test_lowering_daily_limit_discards_already_generated_response(self):
        self.prepare_response()
        (self.root / 'speech-policy.json').write_text(json.dumps({'daily_limit': 0}))
        self.speaker.poll(self.records)
        self.assertEqual(self.feed.rows(), [])

    def test_response_generated_before_night_is_not_published_after_cutoff(self):
        self.now = dt.datetime(2026, 10, 30, 22, 59, 50, tzinfo=speech.TZ).timestamp()
        self.speaker.last_tick = self.now
        self.prepare_response()
        self.now += 20
        self.speaker.poll(self.records)
        self.assertEqual(self.feed.rows(), [])

    def test_task_started_during_generation_prevents_random_interruption(self):
        (self.root / 'speech-policy.json').write_text(json.dumps({'pause_during_tasks': True}))
        self.prepare_response()
        self.speaker.poll({'tasks': [], 'auto': [{'status': 'running'}]})
        self.assertEqual(self.feed.rows(), [])

    def test_resume_discards_response_prepared_before_sleep(self):
        self.prepare_response()
        self.now += 7200
        self.speaker.poll(self.records)
        self.assertEqual(self.feed.rows(), [])

    def test_discarded_topic_can_be_selected_again_and_published_topic_is_remembered(self):
        (self.root / 'speech-policy.json').write_text(json.dumps({'task_topics_enabled': True}))
        due = dt.datetime.fromtimestamp(self.now, speech.TZ) + dt.timedelta(hours=1)
        facts = {'items': [{'item_id': 'topic', 'title': '交表', 'status': 'open',
                            'deadline': due.isoformat()}]}
        with patch.object(speech, 'read_snapshot', return_value=facts):
            self.prepare_response()
            self.assertNotIn('item:topic', self.speaker.state.get('topics', {}))
            self.last_user = self.now
            self.speaker.poll(self.records)
            self.assertEqual(self.feed.rows(), [])
            self.assertNotIn('item:topic', self.speaker.state.get('topics', {}))
            self.last_user = 0
            self.prepare_response()
            self.speaker.poll(self.records)
        self.assertEqual(len(self.feed.rows()), 1)
        today = dt.datetime.fromtimestamp(self.now, speech.TZ).date().isoformat()
        self.assertEqual(self.speaker.state['topics']['item:topic'], today)

    def test_daily_cap_and_night_do_not_generate(self):
        day = dt.datetime.fromtimestamp(self.now, speech.TZ).date().isoformat()
        self.speaker.state.update(day=day, count=6)
        self.due(); self.speaker.poll(self.records)
        self.speaker.state['count'] = 0
        self.now = dt.datetime(2026, 10, 30, 23, tzinfo=speech.TZ).timestamp()
        self.speaker.last_tick = self.now
        self.due(); self.speaker.poll(self.records)
        self.generator.assert_not_called()

    def test_daytime_chat_can_use_a_short_pause_while_background_tasks_run(self):
        self.idle = 12
        self.records = {'tasks': [], 'auto': [{'status': 'running'}]}
        self.prepare_response()
        self.speaker.poll(self.records)
        self.assertEqual(len(self.feed.rows()), 1)

    def test_idle_threshold_is_configurable(self):
        (self.root / 'speech-policy.json').write_text(json.dumps({'min_idle_seconds': 30}))
        self.idle = 12
        self.due()
        self.speaker.poll(self.records)
        self.generator.assert_not_called()

    def test_random_chat_does_not_automatically_repeat_workbench_topics(self):
        with patch.object(speech, 'read_snapshot') as read:
            self.prepare_response()
        read.assert_not_called()
        prompt = self.generator.call_args.args[0]['messages'][-1]['content']
        self.assertIn('这次只闲聊', prompt)
        self.assertIn('不要根据旧记录认定用户还没做完某事', prompt)

    def test_topic_completed_during_generation_is_discarded_before_publication(self):
        (self.root / 'speech-policy.json').write_text(json.dumps({'task_topics_enabled': True}))
        due = dt.datetime.fromtimestamp(self.now, speech.TZ) + dt.timedelta(hours=1)
        facts = {'items': [{'item_id': 'topic', 'title': '交表', 'status': 'open',
                            'deadline': due.isoformat()}]}
        with patch.object(speech, 'read_snapshot', return_value=facts):
            self.prepare_response()
            facts['items'][0]['status'] = 'completed'
            self.speaker.poll(self.records)
        self.assertEqual(self.feed.rows(), [])
        self.assertNotIn('item:topic', self.speaker.state.get('topics', {}))

    def test_disabling_task_topics_discards_prepared_task_message(self):
        (self.root / 'speech-policy.json').write_text(json.dumps({'task_topics_enabled': True}))
        due = dt.datetime.fromtimestamp(self.now, speech.TZ) + dt.timedelta(hours=1)
        facts = {'items': [{'item_id': 'topic', 'title': '交表', 'status': 'open',
                            'deadline': due.isoformat()}]}
        with patch.object(speech, 'read_snapshot', return_value=facts):
            self.prepare_response()
        (self.root / 'speech-policy.json').write_text(json.dumps({'task_topics_enabled': False}))
        self.speaker.poll(self.records)
        self.assertEqual(self.feed.rows(), [])

    def test_resume_reschedules_without_catchup_and_failure_does_not_bubble(self):
        self.now += 7200
        self.due(); self.speaker.poll(self.records)
        self.generator.assert_not_called()
        self.generator.side_effect = RuntimeError('gateway unavailable')
        self.due(); self.speaker.poll(self.records); self.finish()
        self.speaker.poll(self.records)
        self.assertEqual(self.feed.rows(), [])
        self.assertIn('gateway unavailable', self.speaker.last_error)

    def test_notification_survives_random_daily_cap_and_respects_quiet(self):
        self.feed.add('notice', '查好啦', '新的结果已经放到工作台了。')
        (self.root / 'preferences.json').write_text(json.dumps({'muted_until': '9999-01-01T00:00:00+08:00'}))
        self.assertFalse(self.feed.flush_one(self.pet))
        self.pet.say.assert_not_called()
        self.assertEqual(self.feed.rows()[0]['state'], 'quiet')

    def test_workbench_notice_overtakes_queued_random_speech(self):
        self.feed.add('random', '小鱼来找你聊聊', '随机的一句话。')
        self.feed.add('important', '检查完成', '工作台有新结果。')
        self.assertTrue(self.feed.flush_one(self.pet))
        self.pet.say.assert_called_once_with('工作台有新结果。', 18000)
        self.assertFalse(self.feed.flush_one(self.pet))
        self.assertEqual({row['state'] for row in self.feed.rows()}, {'shown', 'quiet'})

    def test_workbench_notification_speaks_the_actual_content(self):
        title, text, url = events.describe_event('notices', {
            'status': 'sent', 'text': '🐟 小鱼来提醒你啦\n\n明天14:30有笔试，记得带准考证。',
        }, {})
        self.assertEqual(title, '工作台有新通知')
        self.assertEqual(text, '明天14:30有笔试，记得带准考证。')
        self.assertNotIn('已读', text)



class RankTopicsTests(unittest.TestCase):
    def setUp(self):
        self.now = dt.datetime(2026, 10, 30, 12, 0, tzinfo=dt.timezone(dt.timedelta(hours=8)))

    def test_deadline_beats_query_result(self):
        facts = {'items': [{'item_id': 'a', 'title': '交表', 'status': 'open',
                            'deadline': '2026-10-31T10:00:00+08:00'}],
                 'tasks': [{'id': 't', 'title': '查公告', 'action': 'query'}],
                 'runs': [{'id': 'r', 'task_id': 't', 'status': 'completed',
                           'finished_at': '2026-10-30T11:00:00+08:00'}]}
        topics = speech.rank_topics(facts, self.now)
        self.assertEqual([t['key'] for t in topics], ['item:a', 'run:r'])
        self.assertEqual(topics[0]['priority'], 0)

    def test_said_today_is_skipped(self):
        facts = {'items': [{'item_id': 'a', 'title': '交表', 'status': 'open',
                            'deadline': '2026-10-31T10:00:00+08:00'}]}
        self.assertEqual(speech.rank_topics(facts, self.now, {'item:a': '2026-10-30'}), [])

    def test_notify_at_is_used_when_there_is_no_deadline(self):
        facts = {'items': [{'item_id': 'a', 'title': '查通知', 'status': 'open',
                            'notify_at': '2026-10-31T10:00:00+08:00'}]}
        topics = speech.rank_topics(facts, self.now)
        self.assertEqual([t['key'] for t in topics], ['item:a'])
        self.assertEqual(topics[0]['priority'], 1)
        self.assertIn('提醒', topics[0]['text'])

    def test_completed_cancelled_and_deferred_items_are_not_random_topics(self):
        for status in ('completed', 'cancelled', 'deferred'):
            with self.subTest(status=status):
                facts = {'items': [{'item_id': 'a', 'title': '交表', 'status': status,
                                    'deadline': '2026-10-31T10:00:00+08:00'}]}
                self.assertEqual(speech.rank_topics(facts, self.now), [])

    def test_far_deadline_and_old_result_are_ignored(self):
        facts = {'items': [{'item_id': 'b', 'title': '以后', 'status': 'open',
                            'deadline': '2026-11-10T10:00:00+08:00'}],
                 'tasks': [{'id': 't', 'title': '旧查询', 'action': 'query'}],
                 'runs': [{'id': 'r', 'task_id': 't', 'status': 'completed',
                           'finished_at': '2026-10-29T11:00:00+08:00'}]}
        self.assertEqual(speech.rank_topics(facts, self.now), [])


if __name__ == '__main__':
    unittest.main()
