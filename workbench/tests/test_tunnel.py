import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from reminder_core.tunnel import TunnelManager


class FakeProcess:
    pid = 12345

    def __init__(self):
        self.returncode = None
        self.terminated = False

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True
        self.returncode = 0

    def kill(self):
        self.terminate()

    def wait(self, timeout=None):
        return self.returncode


class TestTunnelLifecycle(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.calls = []
        self.events = []
        self.emit_url = True

        def launch(argv, **kwargs):
            self.calls.append(argv)
            proc = FakeProcess()
            if self.emit_url:
                (self.base/'cloudflared-console.log').write_text('Ready https://example-tunnel.trycloudflare.com', encoding='utf-8')
            return proc

        self.manager = TunnelManager(8765, self.base, self.events.append, launcher=launch, find_executable=lambda: 'cloudflared', timeout=.1)
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(self.manager.stop)

    def wait_for(self, status):
        deadline = time.monotonic()+3
        while time.monotonic() < deadline:
            if self.manager.snapshot()['status'] == status:
                return self.manager.snapshot()
            time.sleep(.01)
        self.fail('Tunnel did not reach '+status+': '+json.dumps(self.manager.snapshot()))

    def test_default_disabled_and_start_is_idempotent(self):
        self.assertEqual(self.manager.snapshot()['status'], 'disabled')
        self.assertFalse(self.calls)
        self.manager.start()
        self.manager.start()
        state = self.wait_for('running')
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(state['url'], 'https://example-tunnel.trycloudflare.com')
        self.assertIn('http://127.0.0.1:8765', self.calls[0])
        self.assertEqual(self.events[-1]['status'], 'running')

    def test_stop_terminates_process_and_clears_link(self):
        self.manager.start()
        self.wait_for('running')
        process = self.manager.process
        state = self.manager.stop()
        self.assertTrue(process.terminated)
        self.assertEqual(state['status'], 'disabled')
        self.assertIsNone(state['url'])
        self.assertIsNone(state['pid'])
        self.manager.stop()
        self.assertEqual(self.manager.snapshot()['status'], 'disabled')

    def test_unexpected_exit_clears_stale_url(self):
        self.manager.start()
        self.wait_for('running')
        self.manager.process.returncode = 1
        state = self.wait_for('error')
        self.assertIsNone(state['url'])
        self.assertIsNone(state['pid'])
        self.assertIn('退出', state['error'])

    def test_discovery_timeout_terminates_process(self):
        self.emit_url = False
        self.manager.start()
        state = self.wait_for('error')
        self.assertIsNone(state['url'])
        self.assertIn('超时', state['error'])
        self.assertTrue(self.calls)

    def test_missing_executable_reports_error_and_can_retry(self):
        with patch.object(self.manager, 'find_executable', side_effect=RuntimeError('未找到 cloudflared')):
            self.manager.start()
            self.assertIn('未找到', self.wait_for('error')['error'])
        self.manager.start()
        self.assertTrue(self.wait_for('running')['url'])

    def test_cancel_while_starting_prevents_late_process(self):
        entered, release = threading.Event(), threading.Event()

        def blocked_lookup():
            entered.set()
            release.wait(3)
            return 'cloudflared'

        with patch.object(self.manager, 'find_executable', side_effect=blocked_lookup):
            self.manager.start()
            self.assertTrue(entered.wait(2))
            self.manager.stop()
            release.set()
            self.assertEqual(self.manager.snapshot()['status'], 'disabled')
            self.assertFalse(self.calls)


if __name__ == '__main__':
    unittest.main()
