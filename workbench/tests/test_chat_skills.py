"""Fish tools expose item edits, daily schedules and long-term memory."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.contracts import InvocationContext
from runtime import application_components


class SkillToolTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.app = application_components(self.root / 'data.sqlite3', launch_ready=False)
        self.addCleanup(self.app.close)
        self.schemas, self.handlers = self.app.chat_tools()
        self.by_name = {schema['name']: schema for schema in self.schemas}
        self.ctx = InvocationContext('fish', request_id='turn', conversation_id='fish:owner')

    def call(self, name, args, key='key'):
        return self.handlers[name](args, self.ctx, key)

    def test_new_tools_are_offered_with_documented_actions(self):
        for name in ('manage_schedule', 'delete_task', 'remember', 'forget'):
            self.assertIn(name, self.by_name)
        actions = self.by_name['update_item']['input_schema']['properties']['action']['enum']
        self.assertEqual(actions, ['complete', 'cancel', 'postpone', 'progress', 'reopen'])

    def test_external_tools_are_offered_with_read_only_set(self):
        from app.external_tools import READ_ONLY
        for name in ('feishu_search_docs', 'feishu_read_doc', 'read_job_tracker',
                     'read_mail', 'xhs_read', 'xhs_publish', 'update_job_tracker'):
            self.assertIn(name, self.by_name)
        self.assertTrue(set(READ_ONLY) <= set(self.by_name))

    def external_model(self, quote):
        return Mock(side_effect=[
            {'content': [{'type': 'tool_use', 'id': 'like1', 'name': 'xhs_interact',
                          'input': {'operation': 'like', 'feed_id': 'feed1',
                                    'xsec_token': 'token1', 'user_quote': quote}}]},
            {'content': [{'type': 'text', 'text': '已点赞'}]},
        ])

    def test_chat_rejects_fabricated_authorization_and_overrides_false_success(self):
        model = self.external_model('请给这篇笔记点赞')
        with patch('app.external_tools.mcp.call_tool') as external:
            result = self.app.chat({'messages': [
                {'role': 'user', 'content': '只帮我概括这篇笔记'}]}, model)
        external.assert_not_called()
        self.assertIn('用户本轮消息', result['content'][0]['text'])
        self.assertNotIn('已点赞', result['content'][0]['text'])

    def test_chat_does_not_accept_a_quote_from_an_older_user_turn(self):
        with patch('app.external_tools.mcp.call_tool') as external:
            self.app.chat({'messages': [
                {'role': 'user', 'content': '请给这篇笔记点赞'},
                {'role': 'assistant', 'content': '好的'},
                {'role': 'user', 'content': '只概括另一篇笔记'}]},
                self.external_model('请给这篇笔记点赞'))
        external.assert_not_called()

    def test_chat_uses_original_request_for_authorization_after_history_expansion(self):
        original = [{'role': 'user', 'content': '只帮我概括这篇笔记'}]
        with patch('app.external_tools.mcp.call_tool') as external:
            self.app.chat({'messages': [{'role': 'user', 'content': '请给这篇笔记点赞'}]},
                          self.external_model('请给这篇笔记点赞'),
                          fingerprint_messages=original)
        external.assert_not_called()

    def test_chat_accepts_real_text_blocks_and_replays_without_repeating_external_write(self):
        body = {'messages': [{'role': 'user', 'content': [
            {'type': 'text', 'text': '请给这篇笔记点赞'},
            {'type': 'text', 'text': '不用评论'}]}]}
        with patch('app.external_tools.mcp.call_tool',
                   return_value={'ok': True, 'data': {'liked': True}}) as external:
            for _ in range(2):
                result = self.app.chat(body, self.external_model('请给这篇笔记点赞'))
                self.assertEqual(result['content'][0]['text'], '已点赞')
        external.assert_called_once()

    def test_manage_schedule_creates_updates_and_deletes(self):
        plan = self.call('manage_schedule', {
            'operation': 'create_daily', 'title': '喝水', 'text': '起来喝口水',
            'times': ['08:30']})
        self.assertIn('id', plan)
        schedule = self.app.repository.rows('task_schedules')[0]
        self.assertEqual(schedule['action'], 'notify')
        self.assertIn('08:30', schedule['daily_times'])
        updated = self.call('manage_schedule', {
            'operation': 'update_times', 'id': plan['id'], 'times': ['09:00', '21:00']})
        self.assertEqual(updated['times'], ['09:00', '21:00'])
        deleted = self.call('manage_schedule', {'operation': 'delete', 'id': plan['id']})
        self.assertTrue(deleted['deleted'])
        self.assertEqual(self.app.repository.rows('task_schedules'), [])

    def test_manage_schedule_reports_missing_arguments(self):
        with self.assertRaises(ValueError):
            self.call('manage_schedule', {'operation': 'create_daily', 'title': '喝水'})
        with self.assertRaises(ValueError):
            self.call('manage_schedule', {'operation': 'delete'})

    def test_delete_task_removes_the_task(self):
        task = self.call('create_reminder', {
            'title': '交表', 'text': '记得交表', 'at': '2099-01-01T09:00:00+08:00'})
        self.assertTrue(task['id'])
        self.call('delete_task', {'task_id': task['id']}, key='delete:1')
        self.assertEqual(self.app.repository.rows('work_tasks'), [])

    def test_update_item_postpones_and_requires_evidence_for_progress(self):
        self.app.store.upsert_item({'item_id': 'job:one', 'title': '确认面试安排',
                                    'why_now': '需要确认', 'source': '用户对话',
                                    'deadline': None, 'notify_at': None})
        result = self.call('update_item', {
            'item_id': 'job:one', 'action': 'postpone',
            'notify_at': '2099-01-01T10:00:00+08:00',
            'evidence': '用户说改到明年一月'})
        self.assertTrue(result['recorded'])
        self.assertEqual(self.app.store.list_rows('items')[0]['status'], 'deferred')
        with self.assertRaises(ValueError):
            self.call('update_item', {'item_id': 'job:one', 'action': 'postpone'}, key='bad:1')
        with self.assertRaises(ValueError):
            self.call('update_item', {'item_id': 'job:one', 'action': 'progress'}, key='bad:2')

    def test_remember_and_forget_use_the_shared_memory_file(self):
        from reminder_core import fish_link
        common = fish_link.companion_module('common')
        patcher = patch.object(common, 'DATA', self.root / 'companion')
        patcher.start()
        self.addCleanup(patcher.stop)
        saved = self.call('remember', {'text': '喜欢先听结论', 'category': 'preference'})
        self.assertEqual(saved['added'], 1)
        entry = fish_link.companion_module('memory_store').load()['entries'][0]
        self.assertEqual(entry['title'], '喜欢先听结论')
        removed = self.call('forget', {'query': '结论'}, key='forget:1')
        self.assertEqual(removed['removed'], 1)
        self.assertEqual(fish_link.companion_module('memory_store').load()['entries'], [])


if __name__ == '__main__':
    unittest.main()
