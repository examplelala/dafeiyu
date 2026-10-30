import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

BRIDGE = Path(__file__).resolve().parents[1] / 'skill/reminder-progress/scripts/progress.py'


class TestSkillBridge(unittest.TestCase):
    def test_query_bridge_passes_payload_and_flags(self):
        bridge = BRIDGE.parents[2] / 'scheduled-info-check/scripts/tasks.py'
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            (home/'tasks.py').write_text('import json,sys\nprint(json.dumps({"args":sys.argv[1:],"payload":json.loads(sys.stdin.read())}))\n', encoding='utf-8')
            payload = {'title': '查询；$() `literal`', 'action': 'query', 'question': '是否发布？', 'sources': ['https://example.com']}
            env = os.environ | {'REMINDER_APP_HOME': str(home), 'REMINDER_WINDOWS_PYTHON': sys.executable, 'PYTHONIOENCODING': 'utf-8'}
            proc = subprocess.run([sys.executable, str(bridge), 'create', '--input', '-', '--apply', '--run-ready'], input=json.dumps(payload, ensure_ascii=False), capture_output=True, text=True, encoding='utf-8', env=env, timeout=20)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            result = json.loads(proc.stdout)
            self.assertEqual(result['payload'], payload)
            self.assertEqual(result['args'], ['create', '--input', '-', '--run-ready', '--apply'])

    def test_passes_json_without_shell_interpolation_or_model_call(self):
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            (home / 'progress.py').write_text('import json,sys\nprint(json.dumps({"args":sys.argv[1:],"payload":json.loads(sys.stdin.read())}))\n', encoding='utf-8')
            payload = {'item_id': 'job:one', 'action': 'complete', 'evidence': '已完成；保留原话 "quotes" $() `literal`', 'source': 'test', 'observed_at': '2026-10-26T03:00:00+08:00'}
            env = os.environ | {'REMINDER_APP_HOME': str(home), 'REMINDER_WINDOWS_PYTHON': sys.executable, 'PYTHONIOENCODING': 'utf-8'}
            proc = subprocess.run([sys.executable, str(BRIDGE), 'update', '--input', '-', '--apply'], input=json.dumps(payload, ensure_ascii=False), capture_output=True, text=True, encoding='utf-8', env=env, timeout=20)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            result = json.loads(proc.stdout)
            self.assertEqual(result['payload'], payload)
            self.assertEqual(result['args'], ['update', '--input', '-', '--apply'])

    def test_invalid_json_is_rejected_before_invoking_app(self):
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            (home / 'progress.py').write_text('raise RuntimeError("should not run")', encoding='utf-8')
            env = os.environ | {'REMINDER_APP_HOME': str(home), 'REMINDER_WINDOWS_PYTHON': sys.executable, 'PYTHONIOENCODING': 'utf-8'}
            proc = subprocess.run([sys.executable, str(BRIDGE), 'update', '--input', '-'], input='not-json', capture_output=True, text=True, encoding='utf-8', env=env, timeout=20)
            self.assertNotEqual(proc.returncode, 0)
            self.assertFalse(json.loads(proc.stdout)['ok'])
            self.assertNotIn('should not run', proc.stderr)


if __name__ == '__main__':
    unittest.main()
