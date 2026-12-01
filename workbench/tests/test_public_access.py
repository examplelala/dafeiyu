import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from reminder_core.public_access import PublicAccess


class PublicAccessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)

    def configure(self, hosts=None):
        directory = self.base / 'public-access'
        directory.mkdir()
        (directory / 'config.json').write_text(json.dumps({
            'hosts': hosts if hosts is not None else ['work.example.com'],
            'tunnel_id': '12345678-1234-5678-1234-567812345678',
        }))
        (directory / 'tunnel.yml').write_text('ingress: []')

    def wait_for(self, condition):
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            if condition():
                return
            time.sleep(.005)
        self.fail('Named tunnel recovery did not finish')

    def test_temporary_exit_recovers_without_restarting_the_workbench(self):
        self.configure()
        access = PublicAccess(self.base)
        access.RECHECK_SECONDS = access.RETRY_INITIAL = .01
        first, recovered = MagicMock(), MagicMock()
        first.poll.return_value = None
        recovered.poll.return_value = None
        with patch('reminder_core.public_access.os.name', 'nt'), \
                patch('reminder_core.public_access.subprocess.CREATE_NO_WINDOW', 0, create=True), \
                patch('reminder_core.public_access.cloudflared_executable', return_value='cloudflared.exe'), \
                patch('reminder_core.public_access.subprocess.Popen', side_effect=[first, recovered]) as launch:
            try:
                access.start()
                access.start()
                self.assertEqual(launch.call_count, 1)
                first.poll.return_value = 1
                self.wait_for(lambda: access.process is recovered)
                self.assertEqual(launch.call_count, 2)
                access.close()
                recovered.terminate.assert_called_once()
                access.start()  # Closing the owner must prevent a late restart.
                self.assertEqual(launch.call_count, 2)
            finally:
                access.close()

    def test_failed_initial_spawn_retries_and_close_cancels_retry(self):
        self.configure()
        access = PublicAccess(self.base)
        access.RECHECK_SECONDS = access.RETRY_INITIAL = .01
        recovered = MagicMock()
        recovered.poll.return_value = None
        with patch('reminder_core.public_access.os.name', 'nt'), \
                patch('reminder_core.public_access.subprocess.CREATE_NO_WINDOW', 0, create=True), \
                patch('reminder_core.public_access.cloudflared_executable', return_value='cloudflared.exe'), \
                patch('reminder_core.public_access.subprocess.Popen', side_effect=[OSError('temporary failure'), recovered]) as launch:
            try:
                access.start()
                self.wait_for(lambda: access.process is recovered)
                self.assertEqual(launch.call_count, 2)
            finally:
                access.close()

    def test_unconfigured_workbench_does_not_start_a_tunnel(self):
        access = PublicAccess(self.base)
        with patch('reminder_core.public_access.subprocess.Popen') as launch:
            access.start()
            access.close()
        launch.assert_not_called()
        self.assertEqual(access.hosts, set())

    def test_configured_hosts_require_names_without_ports_or_urls(self):
        for hosts in ([], ['https://work.example.com'], ['work.example.com:8765'], [None]):
            with self.subTest(hosts=hosts):
                directory = self.base / 'public-access'
                if directory.exists():
                    for path in directory.iterdir():
                        path.unlink()
                    directory.rmdir()
                self.configure(hosts)
                with self.assertRaises(ValueError):
                    PublicAccess(self.base)

    def test_windows_owns_configured_tunnel_and_stops_only_its_child(self):
        self.configure()
        access = PublicAccess(self.base)
        process = MagicMock()
        process.poll.return_value = None
        with patch('reminder_core.public_access.os.name', 'nt'), \
                patch('reminder_core.public_access.subprocess.CREATE_NO_WINDOW', 0, create=True), \
                patch('reminder_core.public_access.cloudflared_executable', return_value='cloudflared.exe'), \
                patch('reminder_core.public_access.subprocess.Popen', return_value=process) as launch:
            access.start()
            argv = launch.call_args.args[0]
            self.assertIn(str(self.base / 'public-access/tunnel.yml'), argv)
            self.assertEqual(argv[-2:], ['run', access.tunnel_id])
            access.close()
        process.terminate.assert_called_once()
        process.wait.assert_called_once_with(timeout=5)
        self.assertIsNone(access.process)

    @unittest.skipIf(sys.platform == 'win32', 'WSL/Linux startup guard')
    def test_default_linux_startup_refuses_the_production_database(self):
        result = subprocess.run([sys.executable, str(Path(__file__).resolve().parents[1] / 'serve.py'), '--no-browser'],
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 2)
        self.assertIn('WSL', result.stderr)


if __name__ == '__main__':
    unittest.main()
