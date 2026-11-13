import os
import subprocess
import unittest
from unittest.mock import patch

from core import wsl
from reminder_core import links


class TestWslHelper(unittest.TestCase):
    def test_command_uses_configured_distro_and_user(self):
        with patch.object(wsl.os, 'name', 'nt'), \
             patch.dict(os.environ, {'REMINDER_WSL_DISTRO': 'Debian', 'REMINDER_WSL_USER': 'amy'}):
            self.assertEqual(wsl.command(['python3', '-V']),
                             ['wsl.exe', '-d', 'Debian', '-u', 'amy', '--exec', 'python3', '-V'])
            self.assertEqual(wsl.shell('lark-cli x')[-3:], ['bash', '-lc', 'lark-cli x'])

    def test_defaults_and_passthrough_off_windows(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith('REMINDER_WSL_')}
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual((wsl.distro(), wsl.user()), ('Ubuntu', 'karl'))
            with patch.object(wsl.os, 'name', 'posix'):
                self.assertEqual(wsl.command(['true']), ['true'])

    def test_home_override(self):
        with patch.dict(os.environ, {'X_HOME': '/tmp/h'}):
            self.assertEqual(str(wsl.home('X_HOME')).replace('\\', '/'), '/tmp/h')


class TestLinks(unittest.TestCase):
    def fake_run(self, listing):
        def run(argv, **kwargs):
            return subprocess.CompletedProcess(argv, 0, listing.encode('utf-16le'), b'')
        return run

    def test_wsl_running(self):
        with patch.object(wsl.os, 'name', 'nt'), patch.dict(os.environ, {'REMINDER_WSL_DISTRO': 'Ubuntu'}):
            self.assertEqual(links.check_wsl(self.fake_run('Ubuntu\r\n'))['status'], 'ok')
            self.assertEqual(links.check_wsl(self.fake_run('docker-desktop\r\n'))['status'], 'warn')

    def test_wsl_missing_binary(self):
        def broken(*a, **k):
            raise FileNotFoundError('wsl.exe')
        with patch.object(wsl.os, 'name', 'nt'):
            self.assertEqual(links.check_wsl(broken)['status'], 'error')

    def test_claude_error_has_hint(self):
        with patch.object(links, 'claude_executable', side_effect=RuntimeError('未找到 Claude Code')):
            result = links.check_claude()
        self.assertEqual(result['status'], 'error')
        self.assertIn('CLAUDE_CODE_PATH', result['hint'])

    def test_report_takes_worst_status(self):
        fake = lambda status: (lambda: {'id': status, 'name': status, 'status': status, 'detail': '', 'hint': ''})
        with patch.object(links, 'CHECKS', (fake('ok'), fake('warn'))):
            self.assertEqual(links.report()['status'], 'warn')
        with patch.object(links, 'CHECKS', (fake('ok'), fake('error'), fake('warn'))):
            report = links.report()
        self.assertEqual(report['status'], 'error')
        self.assertEqual(len(report['checks']), 3)


if __name__ == '__main__':
    unittest.main()
