"""Execution progress cards mirror evidence without changing outcomes."""
import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.channels.feishu_cards import progress_card, build_card
from core.infrastructure.feishu_threads import FeishuThreads
from core.contracts import Receipt
from reminder_core.execution.progress import ProgressMirror
from reminder_core.execution.events import Recorder
from store import Store


def entries(count):
    return [{'title': '读取公开来源 ' + str(i), 'status': 'completed',
             'kind': 'tool_result', 'detail': 'https://example.com/' + str(i)} for i in range(count)]


class ProgressCardTests(unittest.TestCase):
    def test_card_starts_folded_with_a_summary_and_one_toggle(self):
        card = progress_card(agent='小鱼', title='德邦基金校招', entries=[],
                             started_at='2026-11-08T00:30:02+08:00',
                             now_text='2026-11-08T00:30:10+08:00', run_key='work:one')
        self.assertEqual(card['header']['title']['content'], '小鱼 · 进行中')
        self.assertEqual(card['header']['template'], 'blue')
        body = card['body']['elements']
        self.assertIn('0 条过程记录 · 用时 8 秒', body[0]['content'])
        self.assertEqual(body[1]['text']['content'], '展开执行详情')
        self.assertEqual(body[1]['behaviors'][0]['value']['action'], 'progress:expand')
        self.assertNotIn('读取公开来源', json.dumps(card, ensure_ascii=False))

    def test_expanded_card_pages_eight_entries_and_reports_the_state(self):
        card = progress_card(entries=entries(10), state='completed', expanded=True, page=1,
                             started_at='2026-11-08T00:30:02+08:00',
                             finished_at='2026-11-08T00:30:51+08:00', run_key='work:one')
        self.assertEqual(card['header']['title']['content'], '小鱼 · 已完成')
        self.assertEqual(card['header']['template'], 'green')
        text = json.dumps(card, ensure_ascii=False)
        self.assertIn('读取公开来源 8', text)
        self.assertIn('读取公开来源 9', text)
        self.assertNotIn('读取公开来源 0', text)
        self.assertIn('第 2/2 页', text)
        self.assertIn('上一页', text)
        self.assertNotIn('下一页', text)
        self.assertIn('收起执行详情', text)

    def test_failed_card_stops_with_a_red_header(self):
        card = progress_card(entries=entries(1), state='failed',
                             started_at='2026-11-08T00:30:02+08:00',
                             finished_at='2026-11-08T00:30:09+08:00', run_key='work:one')
        self.assertEqual(card['header']['title']['content'], '小鱼 · 失败')
        self.assertEqual(card['header']['template'], 'red')


class OutcomeLabelTests(unittest.TestCase):
    def test_uncertain_query_is_not_presented_as_a_green_success(self):
        card = build_card('所查首页没有岗位信息，无法确认。',
                          {'card_type': 'query', 'status': 'completed', 'outcome': 'uncertain'})
        labels = [tag['text']['content'] for tag in card['header'].get('text_tag_list', [])]
        self.assertIn('待核对', labels)
        self.assertEqual(card['header']['template'], 'orange')

    def test_not_found_and_found_use_their_own_labels(self):
        not_found = build_card('没有找到', {'card_type': 'query', 'status': 'completed', 'outcome': 'not_found'})
        found = build_card('找到了', {'card_type': 'query', 'status': 'completed', 'outcome': 'found'})
        self.assertIn('未找到', json.dumps(not_found, ensure_ascii=False))
        self.assertIn('已找到', json.dumps(found, ensure_ascii=False))
        self.assertEqual(found['header']['template'], 'green')


class FakeChannel:
    def __init__(self, path):
        self.config = {'enabled': True, 'chat_id': 'oc_fish', 'profile': 'cli_test',
                       'route_path': str(path)}
        self.threads = FeishuThreads(path)
        self.sent, self.updated = [], []

    def load_config(self):
        return self.config

    def thread_store(self, config):
        return self.threads

    def send_card_payload(self, card, key='', metadata=None, config=None):
        self.sent.append((key, card, metadata))
        return Receipt('feishu', 'om_progress', '2026-11-08T00:30:02+08:00')

    def update_card_payload(self, message_id, card, config=None):
        self.updated.append((message_id, card))


class ProgressMirrorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'routes.sqlite3'
        self.channel = FakeChannel(self.path)

    def task(self, **changes):
        return {'action': 'query', 'conversation_id': 'fish:owner', 'title': '德邦基金校招', **changes}

    def test_only_chat_initiated_queries_open_a_card(self):
        self.assertIsNone(ProgressMirror.start('work:scan', self.task(action='scan'), self.channel))
        self.assertIsNone(ProgressMirror.start('work:owner', self.task(conversation_id=''), self.channel))
        mirror = ProgressMirror.start('work:query', self.task(), self.channel)
        self.assertIsNotNone(mirror)
        self.assertEqual(mirror.message_id, 'om_progress')
        self.assertEqual(self.channel.sent[0][0], 'progress:work:query')
        self.assertEqual(self.channel.sent[0][1]['header']['title']['content'], '小鱼 · 进行中')

    def test_record_and_finish_update_the_same_message(self):
        mirror = ProgressMirror.start('work:query', self.task(), self.channel)
        mirror.record('读取公开来源', 'running', {'url': 'https://example.com'}, step_id='a')
        mirror.record('读取公开来源', 'completed', {'url': 'https://example.com'}, step_id='a')
        self.channel.threads.update_progress(mirror.message_id, expanded=1)
        mirror.finish('completed')
        message_id, card = self.channel.updated[-1]
        self.assertEqual(message_id, 'om_progress')
        self.assertEqual(card['header']['title']['content'], '小鱼 · 已完成')
        text = json.dumps(card, ensure_ascii=False)
        self.assertIn('工具调用', text)
        self.assertIn('工具结果', text)
        self.assertIn('2 条过程记录', text)
        row = self.channel.threads.find_progress_run('work:query')
        self.assertEqual(row['state'], 'completed')
        self.assertEqual(len(json.loads(row['entries'])), 2)

    def test_recorder_mirrors_only_inserted_evidence(self):
        store = Store(Path(self.temp.name) / 'evidence.sqlite3')
        seen = []
        trace = Recorder(store, 'work:one', on_event=lambda title, status='completed', **kw: seen.append((title, status)))
        trace.emit('读取来源', 'running', event_key='same')
        trace.emit('读取来源', 'running', event_key='same')
        self.assertEqual(seen, [('读取来源', 'running')])

    def test_finished_duration_survives_reopening_the_card(self):
        tick=['2026-11-08T10:00:00+08:00']
        mirror=ProgressMirror.start('work:query',self.task(),self.channel,clock=lambda:tick[0])
        tick[0]='2026-11-08T10:01:00+08:00'
        mirror.finish('completed')
        tick[0]='2026-11-08T11:00:00+08:00'
        reopened=ProgressMirror.start('work:query',self.task(),self.channel,clock=lambda:tick[0])
        self.assertEqual(reopened.finished_at,'2026-11-08T10:01:00+08:00')
        self.assertIn('用时 60 秒',reopened.render()['body']['elements'][0]['content'])
        reopened.finish('completed')
        self.assertEqual(reopened.finished_at,'2026-11-08T10:01:00+08:00')

    def test_worker_updates_preserve_the_users_expansion_and_page(self):
        mirror=ProgressMirror.start('work:query',self.task(),self.channel)
        for index in range(10):mirror.record('步骤 '+str(index))
        self.channel.threads.update_progress(mirror.message_id,expanded=1,page=1)
        mirror.sync(force=True)
        text=json.dumps(self.channel.updated[-1][1],ensure_ascii=False)
        self.assertIn('收起执行详情',text)
        self.assertIn('第 2/2 页',text)
        self.assertIn('步骤 9',text)
        self.assertNotIn('步骤 0',text)

    def test_chat_progress_is_isolated_from_background_query_and_daily_history(self):
        from core.contracts import InvocationContext
        context=InvocationContext('fish',request_id='turn1',conversation_id='fish:owner')
        mirror=ProgressMirror.start_chat(context,'搜索公开信息\n\n[配图] extra',self.channel)
        self.assertTrue(mirror.run_key.startswith('chat:'))
        self.assertEqual(mirror.title,'搜索公开信息')
        mirror.record('search_web','running',{'input':{'query':'测试查询'}})
        mirror.record('search_web','completed',{'output':{'engine':'test','results':[{}]}})
        mirror.finish('completed')
        row=self.channel.threads.find_progress(mirror.message_id)
        data=json.loads(row['entries'])
        self.assertEqual(data[0]['title'],'搜索公开网页')
        self.assertIn('测试查询',data[0]['detail'])
        self.assertIn('1 条',data[1]['detail'])

    def test_edits_are_serialized_between_separate_repository_instances(self):
        other=FeishuThreads(self.path)
        with self.channel.threads.progress_lock('om_progress'):
            with self.assertRaises(TimeoutError):
                with other.progress_lock('om_progress',timeout=0.05):pass
        with other.progress_lock('om_progress',timeout=0.05):pass


class ChatFlowTests(unittest.TestCase):
    def run_flow(self, responses, actions=None, **options):
        from core.application.chat import ChatFlow
        from core.contracts import InvocationContext
        from unittest.mock import Mock
        repository = Mock()
        repository.claim_action.return_value = ('key', None)
        model = Mock(side_effect=responses)
        context = InvocationContext('fish', request_id='turn', conversation_id='fish:owner')
        result = ChatFlow(model, [], actions or {}, repository, **options).run(
            {'messages': [{'role': 'user', 'content': '查一下'}]}, context)
        return result

    def test_normal_chat_does_not_create_a_progress_card(self):
        from unittest.mock import Mock
        factory = Mock()
        self.run_flow([{'content': [{'type': 'text', 'text': '你好'}]}], progress_factory=factory)
        factory.assert_not_called()

    def test_read_only_failure_has_a_failed_execution_card_and_a_normal_reply(self):
        from unittest.mock import Mock
        observer = Mock()
        result = self.run_flow([
            {'content': [{'type': 'tool_use', 'id': 's1', 'name': 'search_web', 'input': {'query': '查询'}}]},
            {'content': [{'type': 'text', 'text': '这次搜索未能完成。'}]}],
            {'search_web': lambda *a: {'error': '搜索超时'}}, read_only_tools=('search_web',),
            progress_factory=lambda *a: observer)
        self.assertEqual(result['content'][0]['text'], '这次搜索未能完成。')
        self.assertEqual([call.args[1] for call in observer.record.call_args_list], ['running', 'failed'])
        observer.finish.assert_called_once_with('failed')

    def test_progress_delivery_failure_does_not_repeat_or_fail_business_operation(self):
        from unittest.mock import Mock
        action = Mock(return_value={'id': 'saved', 'action': 'query', 'status': 'ready'})
        observer = Mock()
        observer.record.side_effect = RuntimeError('card transport down')
        observer.finish.side_effect = RuntimeError('card transport down')
        result = self.run_flow([
            {'content': [{'type': 'tool_use', 'id': 'q1', 'name': 'query_public', 'input': {}}]},
            {'content': [{'type': 'text', 'text': '已创建查询。'}]}],
            {'query_public': action}, progress_factory=lambda *a: observer)
        action.assert_called_once()
        self.assertEqual(result['created'][0]['id'], 'saved')

    def test_tool_limit_does_not_claim_a_read_only_search_will_keep_running(self):
        result = self.run_flow([
            {'content': [{'type': 'tool_use', 'id': 's1', 'name': 'search_web', 'input': {}}]}],
            {'search_web': lambda *a: {'results': []}}, read_only_tools=('search_web',), max_steps=1)
        text = result['content'][0]['text']
        self.assertIn('已停止', text)
        self.assertNotIn('照常执行', text)
        self.assertNotIn('已创建的任务', text)

    def test_write_quota_stops_further_mutations_in_one_step(self):
        from unittest.mock import Mock
        action = Mock(return_value={'id': 'task', 'action': 'notify', 'status': 'pending'})
        calls = [{'type': 'tool_use', 'id': 'c%d' % index, 'name': 'create_reminder', 'input': {'n': index}}
                 for index in range(6)]
        result = self.run_flow([{'content': calls}, {'content': [{'type': 'text', 'text': '好的'}]}],
                               {'create_reminder': action}, read_only_tools=('search_web',))
        self.assertEqual(action.call_count, 4)
        self.assertEqual(result['content'][0]['text'], '好的')

    def test_read_calls_use_the_larger_per_step_limit(self):
        from unittest.mock import Mock
        action = Mock(return_value={'results': []})
        calls = [{'type': 'tool_use', 'id': 'r%d' % index, 'name': 'search_web', 'input': {'n': index}}
                 for index in range(10)]
        self.run_flow([{'content': calls}, {'content': [{'type': 'text', 'text': '查完了'}]}],
                      {'search_web': action}, read_only_tools=('search_web',))
        self.assertEqual(action.call_count, 8)

    def test_exhausted_budget_prevents_the_next_operation_and_resets_context(self):
        from core.application.chat import remaining_tool_seconds
        from unittest.mock import Mock
        tick = [0.0]
        def first(*args):
            self.assertEqual(remaining_tool_seconds(), 1)
            tick[0] = 2
            return {'results': []}
        second = Mock()
        with patch('core.application.chat.time.monotonic', side_effect=lambda: tick[0]):
            self.run_flow([{'content': [
                {'type': 'tool_use', 'id': 's1', 'name': 'search_web', 'input': {}},
                {'type': 'tool_use', 'id': 'r1', 'name': 'create_reminder', 'input': {}}]}],
                {'search_web': first, 'create_reminder': second}, deadline_seconds=1)
        second.assert_not_called()
        self.assertIsNone(remaining_tool_seconds())

    def test_slow_progress_delivery_cannot_start_a_business_action_after_deadline(self):
        from unittest.mock import Mock
        tick = [0.0]
        observer = Mock()
        observer.record.side_effect = lambda *a, **kw: tick.__setitem__(0, 2)
        action = Mock()
        with patch('core.application.chat.time.monotonic', side_effect=lambda: tick[0]):
            self.run_flow([{'content': [
                {'type': 'tool_use', 'id': 'r1', 'name': 'create_reminder', 'input': {}}]}],
                {'create_reminder': action}, deadline_seconds=1, progress_factory=lambda *a: observer)
        action.assert_not_called()

    def test_partial_tool_failure_keeps_the_model_answer_and_reports_the_task(self):
        from core.application.chat import ChatFlow

        class Conversations:
            def record(self, *args, **kwargs):
                pass
            def claim_action(self, context, name, args, number):
                return ('key:' + name, None)
            def finish_action(self, *args):
                pass

        calls = []
        def model(body, tools):
            calls.append(1)
            if len(calls) == 1:
                return {'content': [
                    {'type': 'tool_use', 'id': 't1', 'name': 'query_public', 'input': {'title': '德邦基金'}},
                    {'type': 'tool_use', 'id': 't2', 'name': 'create_reminder',
                     'input': {'title': '提醒', 'text': 'x', 'at': '2026-11-09T09:00:00+08:00'}}]}
            return {'content': [{'type': 'text', 'text': '我已经帮你提交查询了。'}]}

        def query(args, context, key):
            return {'id': 'task1', 'action': 'query', 'title': '德邦基金校招', 'status': 'ready'}

        def reminder(args, context, key):
            raise ValueError('时间格式不对')

        flow = ChatFlow(model, [], {'query_public': query, 'create_reminder': reminder}, Conversations())
        result = flow.run({'messages': [{'role': 'user', 'content': '查一下德邦基金校招'}]}, object())
        text = result['content'][0]['text']
        self.assertIn('我已经帮你提交查询了。', text)
        self.assertIn('需要留意', text)
        self.assertIn('时间格式不对', text)
        self.assertEqual(result['created'][0]['card_type'], 'query')
        self.assertEqual(result['created'][0]['id'], 'task1')

    def test_read_only_misses_and_receipts_stay_out_of_the_reply(self):
        from core.application.chat import ChatFlow

        class Conversations:
            def record(self, *args, **kwargs):
                pass
            def claim_action(self, context, name, args, number):
                return ('key:' + name, None)
            def finish_action(self, *args):
                pass

        calls = []
        def model(body, tools):
            calls.append(1)
            if len(calls) == 1:
                return {'content': [
                    {'type': 'tool_use', 'id': 't1', 'name': 'get_execution',
                     'input': {'id': 'missing'}},
                    {'type': 'tool_use', 'id': 't2', 'name': 'query_public',
                     'input': {'title': '德邦基金'}}]}
            return {'content': [{'type': 'text', 'text': '已经提交查询了。'}]}

        def execution(args, context, key):
            return {'error': '执行不存在'}

        def query(args, context, key):
            return {'id': 'task1', 'action': 'query', 'title': '德邦基金校招', 'status': 'ready'}

        flow = ChatFlow(model, [], {'get_execution': execution, 'query_public': query},
                        Conversations(), read_only_tools=('get_execution',))
        result = flow.run({'messages': [{'role': 'user', 'content': '查一下德邦基金校招'}]}, object())
        text = result['content'][0]['text']
        self.assertEqual(text, '已经提交查询了。')
        self.assertNotIn('执行不存在', text)
        self.assertNotIn('操作记录', text)
        self.assertEqual(result['created'][0]['id'], 'task1')

    def test_read_only_failure_alone_keeps_the_model_answer(self):
        from core.application.chat import ChatFlow

        class Conversations:
            def record(self, *args, **kwargs):
                pass
            def claim_action(self, context, name, args, number):
                return ('key:' + name, None)
            def finish_action(self, *args):
                pass

        calls = []
        def model(body, tools):
            calls.append(1)
            if len(calls) == 1:
                return {'content': [{'type': 'tool_use', 'id': 't1', 'name': 'get_execution',
                                     'input': {'id': 'missing'}}]}
            return {'content': [{'type': 'text', 'text': '暂时没查到记录。'}]}

        flow = ChatFlow(model, [], {'get_execution': lambda a, c, k: {'error': '执行不存在'}},
                        Conversations(), read_only_tools=('get_execution',))
        result = flow.run({'messages': [{'role': 'user', 'content': '上次执行怎么样'}]}, object())
        self.assertEqual(result['content'][0]['text'], '暂时没查到记录。')


class SearchToolTests(unittest.TestCase):
    def app(self):
        from app.application import Application
        return Application.__new__(Application)

    def test_validates_and_forwards_to_the_isolated_search_client(self):
        expected={'query':'德邦基金 校招','engine':'test','results':[]}
        with patch('reminder_core.web_search.search_public',return_value=expected) as search:
            self.assertEqual(self.app().search_web({'query':' 德邦基金 校招 ','count':3,
                                                  'site':'https://www.example.com/'}), expected)
        self.assertEqual(search.call_args.args[0]['site'],'www.example.com')
        self.assertEqual(search.call_args.args[0]['query'],'德邦基金 校招')

    def test_search_rejects_invalid_filters_before_starting_a_process(self):
        with patch('reminder_core.web_search.search_public') as search:
            for args in ({'query':' '},{'query':'查询','count':0},{'query':'查询','freshness':'forever'},
                         {'query':'查询','site':'https://user:secret@example.com'},
                         {'query':'查询','site':'example.com/private/path'}):
                with self.assertRaises(ValueError):
                    self.app().search_web(args)
        search.assert_not_called()


if __name__ == '__main__':
    unittest.main()
