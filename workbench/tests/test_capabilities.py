"""The capability registry is the only door for side effects."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from store import Store
from reminder_core import capabilities
from reminder_core.repository import TaskRepository
from reminder_core.task_service import TaskService


class RegistryTests(unittest.TestCase):
    def test_every_capability_has_a_level_and_summary(self):
        for cap in capabilities.registry().values():
            self.assertIn(cap.level, ("L0", "L1", "L2"))
            self.assertTrue(cap.summary)
            self.assertTrue(cap.name)

    def test_unknown_capability(self):
        with self.assertRaises(capabilities.CapabilityError):
            capabilities.get("shell.run")


class ConfirmationTests(unittest.TestCase):
    def test_l2_requires_confirmation(self):
        with self.assertRaises(capabilities.ConfirmationRequired) as caught:
            capabilities.execute("message.send", {"text": "hi"}, ctx=None)
        self.assertEqual(caught.exception.capability, "message.send")

    def test_l2_runs_after_confirmation(self):
        receipt = type("R", (), {"channel": "feishu", "message_id": "om_1", "at": "now"})()
        with patch("core.channels.send", return_value=receipt) as sender:
            result = capabilities.execute("message.send", {"text": "hi"}, ctx=None, confirm=True)
        sender.assert_called_once_with("feishu", "hi", "")
        self.assertEqual(result["message_id"], "om_1")


class ScheduleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / "data.sqlite3")
        self.repo = TaskRepository(self.store)
        self.service = TaskService(self.repo)
        self.ctx = capabilities.Context(self.service, self.repo, self.store)

    def test_schedule_and_cancel(self):
        task = capabilities.execute("task.schedule", {
            "title": "查公告", "action": "query", "question": "发布了吗？",
            "sources": ["https://example.com"], "execute_at": "2099-01-01T09:00:00+08:00",
            "notify": True}, self.ctx)
        self.assertEqual(task["status"], "pending")
        cancelled = capabilities.execute("task.cancel", {"task_id": task["id"]}, self.ctx)
        self.assertEqual(cancelled["status"], "cancelled")

    def test_remind_create(self):
        task = capabilities.execute("remind.create", {
            "title": "交表", "text": "记得交表", "at": "2099-01-01T10:00:00+08:00"}, self.ctx)
        self.assertEqual(task["action"], "notify")
        self.assertEqual(task["status"], "pending")


if __name__ == "__main__":
    unittest.main()
