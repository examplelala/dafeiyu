import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from reminder_core.model_adapter import claude_executable


class TestClaudeExecutable(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        env = {k: v for k, v in os.environ.items() if k != 'CLAUDE_CODE_PATH'}
        patcher = patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        which = patch('reminder_core.model_adapter.shutil.which', return_value=None)
        which.start()
        self.addCleanup(which.stop)

    def make(self, *parts):
        path = self.root.joinpath(*parts)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'')
        return path

    def test_finds_hashed_desktop_layout(self):
        exe = self.make('2.1.321', 'd0e23af87588', 'claude.exe')
        self.assertEqual(claude_executable([self.root]), str(exe))

    def test_finds_flat_desktop_layout(self):
        exe = self.make('2.1.300', 'claude.exe')
        self.assertEqual(claude_executable([self.root]), str(exe))

    def test_prefers_newest_build(self):
        old = self.make('2.1.300', 'claude.exe')
        new = self.make('2.1.321', 'abc', 'claude.exe')
        past = time.time() - 3600
        os.utime(old, (past, past))
        self.assertEqual(claude_executable([self.root]), str(new))

    def test_path_wins_over_desktop_copy(self):
        self.make('2.1.321', 'abc', 'claude.exe')
        with patch('reminder_core.model_adapter.shutil.which', return_value='C:/bin/claude.exe'):
            self.assertEqual(claude_executable([self.root]), 'C:/bin/claude.exe')

    def test_env_override(self):
        exe = self.make('custom', 'claude.exe')
        with patch.dict(os.environ, {'CLAUDE_CODE_PATH': str(exe)}):
            self.assertEqual(claude_executable([]), str(exe))

    def test_env_override_missing_file_is_explicit(self):
        with patch.dict(os.environ, {'CLAUDE_CODE_PATH': str(self.root / 'nope.exe')}):
            with self.assertRaisesRegex(RuntimeError, 'CLAUDE_CODE_PATH'):
                claude_executable([self.root])

    def test_missing_names_searched_folders(self):
        with self.assertRaisesRegex(RuntimeError, 'CLAUDE_CODE_PATH') as ctx:
            claude_executable([self.root])
        self.assertIn(str(self.root), str(ctx.exception))


if __name__ == '__main__':
    unittest.main()
