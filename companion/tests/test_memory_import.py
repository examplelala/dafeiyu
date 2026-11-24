"""Import adapters stay read-only in preview and idempotent on apply."""
import contextlib
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import common
import memory_import
import memory_store


class MemoryImportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.data = self.root / 'data'
        patcher = patch.object(common, 'DATA', self.data)
        patcher.start()
        self.addCleanup(patcher.stop)

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
        return path

    def run_cli(self, *args):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = memory_import.main(list(args))
        return code, output.getvalue()

    def test_claude_memory_reads_frontmatter_and_body(self):
        folder = self.root / 'claude'
        folder.mkdir()
        self.write('claude/MEMORY.md', '- [Index](a.md)\n')
        self.write('claude/a.md', '---\nname: 求职主线\ndescription: x\ntype: project\n---\n正在比较两个 offer。\n')
        self.write('claude/b.md', '---\nname: 协作偏好\ntype: feedback\n---\n先说结论。\n')
        rows = memory_import.claude_memory(folder)
        self.assertEqual([row['category'] for row in rows], ['project', 'feedback'])
        self.assertEqual(rows[0]['title'], '求职主线')

    def test_memo_lines_classifies_flat_notes(self):
        path = self.write('memo.md', '# 备忘\n- 兴业银行 offer 在成都\n- 喜欢简洁直接的表达\n\n')
        rows = memory_import.memo_lines(path)
        self.assertEqual(len(rows), 2)
        self.assertEqual([row['category'] for row in rows], ['job', 'preference'])

    def test_workbuddy_sections_keep_heading_context(self):
        path = self.write('MEMORY.md', '## 求职\n- 11 月有工行面试\n## 工具\n- 使用 lark-cli\n')
        rows = memory_import.workbuddy_sections(path)
        self.assertEqual(len(rows), 2)
        self.assertIn('求职：', rows[0]['text'])

    def test_detect_prefers_sections_for_a_memory_index_directory(self):
        folder = self.root / 'notes'
        folder.mkdir()
        self.write('notes/MEMORY.md', '## 求职\n- 11 月有面试\n')
        self.assertEqual(memory_import.detect(folder), 'workbuddy-sections')

    def test_agents_md_becomes_rules(self):
        path = self.write('AGENTS.md', '## 运行\n- 正式服务只在 Windows 运行\n- 不要在 WSL 启动正式库\n')
        rows = memory_import.agents_md(path)
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row['category'] == 'rule' for row in rows))

    def test_preview_does_not_write_and_apply_is_idempotent(self):
        path = self.write('memo.md', '- 喜欢简洁直接\n- 住在成都\n')
        code, output = self.run_cli('--source', str(path), '--type', 'memo-lines')
        self.assertEqual(code, 0)
        self.assertIn('预览', output)
        self.assertFalse((self.data / 'memory.json').exists())
        common.save_memory({'name': '小鱼', 'user_name': '你', 'notes': '旧偏好'})
        code, output = self.run_cli('--source', str(path), '--type', 'memo-lines', '--apply')
        self.assertEqual(code, 0)
        self.assertEqual(len(memory_store.load()['entries']), 2)
        backups = list((self.data / 'memory-backups').glob('*.json'))
        self.assertEqual(len(backups), 1)
        code, output = self.run_cli('--source', str(path), '--type', 'memo-lines', '--apply')
        self.assertEqual(code, 0)
        self.assertEqual(len(memory_store.load()['entries']), 2)

    def test_imported_secret_is_redacted(self):
        path = self.write('memo.md', '- api_key=supersecret123456 不要泄露\n')
        self.run_cli('--source', str(path), '--type', 'memo-lines', '--apply')
        text = memory_store.load()['entries'][0]['text']
        self.assertNotIn('supersecret123456', text)
        self.assertIn('[已隐藏]', text)

    def test_cli_replace_is_scoped_to_the_selected_file(self):
        first = self.write('a.md', '- 喜欢先看结论\n')
        second = self.write('b.md', '- 住在成都\n')
        self.run_cli('--source', str(first), '--source', str(second),
                     '--type', 'memo-lines', '--apply')
        first.write_text('- 喜欢先看依据\n', encoding='utf-8')
        code, _ = self.run_cli('--source', str(first), '--type', 'memo-lines',
                               '--replace', '--apply')
        self.assertEqual(code, 0)
        self.assertEqual({entry['text'] for entry in memory_store.load()['entries']},
                         {'喜欢先看依据', '住在成都'})

    def test_missing_source_reports_error(self):
        code, output = self.run_cli('--source', str(self.root / 'missing'), '--type', 'memo-lines')
        self.assertEqual(code, 1)


if __name__ == '__main__':
    unittest.main()
