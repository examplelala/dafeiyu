"""Long-term memory entries keep identity fields and render within budget."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import common
import memory_store


class MemoryStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        patcher = patch.object(common, 'DATA', self.root)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_identity_save_preserves_imported_entries(self):
        common.save_memory({'name': '小鱼', 'user_name': '你', 'notes': '简洁'})
        memory_store.save_entries([{'category': 'job', 'title': '求职', 'text': '兴业银行 offer'}])
        common.save_memory({'name': '小鱼', 'user_name': '你', 'notes': '新的偏好'})
        value = common.memory()
        self.assertEqual(value['notes'], '新的偏好')
        self.assertEqual(len(value['entries']), 1)
        self.assertEqual(value['entries'][0]['category'], 'job')

    def test_entries_are_deduplicated_and_counted(self):
        rows = [{'category': 'rule', 'text': '必须在 Windows 运行'},
                {'category': 'rule', 'text': '必须在 Windows 运行'},
                {'category': 'rule', 'text': '不要在 WSL 启动正式服务'}]
        result = memory_store.save_entries(rows)
        self.assertEqual(result['added'], 2)
        self.assertEqual(result['skipped'], 1)
        self.assertEqual(result['total'], 2)
        again = memory_store.save_entries(rows)
        self.assertEqual(again['added'], 0)

    def test_render_keeps_pinned_and_reports_omissions(self):
        memory_store.save_entries([
            {'category': 'profile', 'text': '旧' * 80, 'pinned': False},
            {'category': 'rule', 'text': '固定记住这一条', 'pinned': True},
            {'category': 'project', 'text': '新' * 80, 'pinned': False},
        ])
        text = memory_store.render_entries(budget=200)
        self.assertIn('固定记住这一条', text)
        self.assertIn('因上下文预算未注入', text)

    def test_redaction_hides_credentials_but_keeps_navigation_ids(self):
        memory_store.save_entries([{
            'text': 'api_key=supersecret123456 Bearer abcdefghijklmnopqrstuvwxyz '
                    'chat_id oc_f55d6d76154d2087089e49a730408884'}])
        entry = memory_store.load()['entries'][0]
        self.assertNotIn('supersecret123456', entry['text'])
        self.assertNotIn('abcdefghijklmnopqrstuvwxyz', entry['text'])
        self.assertIn('oc_f55d6d76154d2087089e49a730408884', entry['text'])

    def test_title_is_redacted_like_the_body(self):
        memory_store.save_entries([{
            'title': 'token sk-abcdefghijklmnopqrstu',
            'text': '无关正文'}])
        entry = memory_store.load()['entries'][0]
        self.assertNotIn('abcdefghijklmnopqrstu', entry['title'])

    def test_update_rewrites_changed_source_in_place(self):
        source = {'source': 'memo-lines', 'source_path': '/notes.md', 'title': '偏好'}
        first = memory_store.save_entries([source | {'text': '先说结论'}])
        self.assertEqual(first['added'], 1)
        second = memory_store.save_entries([source | {'text': '先说结论，再给依据'}], update=True)
        self.assertEqual(second['added'], 0)
        self.assertEqual(second['updated'], 1)
        entries = memory_store.load()['entries']
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]['text'], '先说结论，再给依据')

    def test_replace_keeps_entries_from_other_sources(self):
        memory_store.save_entries([
            {'source': '小鱼对话', 'text': '用户不喜欢下雨天跑步'},
            {'source': 'memo-lines', 'source_path': '/a.md', 'title': '旧', 'text': '旧备注'}])
        result = memory_store.save_entries(
            [{'source': 'memo-lines', 'source_path': '/a.md', 'title': '新', 'text': '新备注'}],
            replace=True)
        self.assertEqual(result['total'], 2)
        self.assertEqual(sorted(entry['source'] for entry in memory_store.load()['entries']),
                         ['memo-lines', '小鱼对话'])

    def test_replace_one_file_keeps_other_files_of_the_same_import_type(self):
        memory_store.save_entries([
            {'source': 'memo-lines', 'source_path': '/a.md', 'text': 'A 旧记忆'},
            {'source': 'memo-lines', 'source_path': '/b.md', 'text': 'B 应保留的记忆'},
            {'source': '小鱼对话', 'text': '聊天里记住的偏好'},
        ])
        memory_store.save_entries([
            {'source': 'memo-lines', 'source_path': '/a.md', 'text': 'A 新记忆'},
        ], replace=True)
        self.assertEqual({entry['text'] for entry in memory_store.load()['entries']},
                         {'A 新记忆', 'B 应保留的记忆', '聊天里记住的偏好'})

    def test_summary_exposes_counts_without_full_text(self):
        memory_store.save_entries([{'category': 'job', 'title': 'A', 'text': '很长' * 100},
                                   {'category': 'job', 'title': 'B', 'text': '另一条'}])
        summary = memory_store.summary()
        self.assertEqual(summary['count'], 2)
        self.assertEqual(summary['categories'][0]['count'], 2)
        self.assertEqual([row['title'] for row in summary['recent']], ['A', 'B'])
        self.assertNotIn('text', summary['recent'][0])

    def test_old_memory_file_still_loads(self):
        (self.root / 'memory.json').write_text(json.dumps({'name': '旧名', 'notes': '旧偏好'}), encoding='utf-8')
        value = common.memory()
        self.assertEqual(value['name'], '旧名')
        self.assertEqual(value['user_name'], '你')
        self.assertEqual(value['entries'], [])


if __name__ == '__main__':
    unittest.main()
