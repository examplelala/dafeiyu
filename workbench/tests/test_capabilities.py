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

    def test_daily_schedule_materializes_notifying_tasks_and_updates_times(self):
        import datetime as dt
        from reminder_core.settings import parse_time
        plan = capabilities.execute("schedule.create", {
            "title": "喝水", "text": "起来走两步，喝口水", "times": ["08:30"]}, self.ctx)
        self.assertTrue(plan["id"].startswith("daily-"))
        row = self.repo.rows("task_schedules")[0]
        self.assertEqual(row["action"], "notify")
        self.repo.materialize_schedules(parse_time(row["next_at"]) + dt.timedelta(minutes=1))
        task = self.repo.rows("work_tasks")[0]
        self.assertEqual(task["action"], "notify")
        self.assertTrue(task["notify"])
        self.assertIn("喝口水", task["params"]["text"])
        updated = capabilities.execute("schedule.update", {
            "id": plan["id"], "times": ["09:15", "21:00"]}, self.ctx)
        self.assertEqual(updated["times"], ["09:15", "21:00"])
        capabilities.execute("schedule.delete", {"id": plan["id"]}, self.ctx)
        self.assertEqual(self.repo.rows("task_schedules"), [])
        self.assertEqual(self.repo.rows("work_tasks"), [])

    def test_update_times_refuses_a_missing_plan(self):
        with self.assertRaises(ValueError):
            capabilities.execute("schedule.update", {"id": "daily-missing", "times": ["08:00"]}, self.ctx)

    def test_item_update_forwards_postpone_fields(self):
        import datetime as dt
        from reminder_core.settings import TZ
        self.store.upsert_item({"item_id": "job:one", "title": "确认面试安排",
                                "why_now": "需要确认", "source": "用户对话",
                                "deadline": None, "notify_at": None})
        result = capabilities.execute("item.update", {
            "item_id": "job:one", "action": "postpone",
            "notify_at": "2099-01-01T10:00:00+08:00",
            "evidence": "用户说改到明年一月", "request_key": "postpone:1",
            "observed_at": dt.datetime.now(TZ).isoformat(timespec="seconds")}, self.ctx)
        self.assertTrue(result["recorded"])
        item = self.store.list_rows("items")[0]
        self.assertEqual(item["status"], "deferred")
        self.assertEqual(item["not_before"], "2099-01-01T10:00:00+08:00")




class DeleteTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / "data.sqlite3")
        self.repo = TaskRepository(self.store)
        self.service = TaskService(self.repo)
        self.ctx = capabilities.Context(self.service, self.repo, self.store)

    def test_delete_task_removes_it_and_its_records(self):
        task = capabilities.execute("remind.create", {
            "title": "交表", "text": "记得交表", "at": "2099-01-01T10:00:00+08:00"}, self.ctx)
        self.assertTrue(self.repo.delete_task(task["id"]))
        self.assertEqual(len(self.repo.rows("work_tasks")), 0)
        self.assertFalse(self.repo.delete_task(task["id"]))

    def test_delete_refuses_while_running(self):
        task = capabilities.execute("remind.create", {
            "title": "交表", "text": "记得交表", "at": "2099-01-01T10:00:00+08:00"}, self.ctx)
        with self.store.connect() as db:
            db.execute("UPDATE work_tasks SET status='running' WHERE id=?", (task["id"],))
        with self.assertRaises(ValueError):
            self.ctx.repository.delete_task(task["id"])

    def test_delete_schedule_removes_its_pending_tasks(self):
        import datetime as dt
        base = dt.datetime(2026, 10, 30, 2, 0, tzinfo=dt.timezone(dt.timedelta(hours=8)))
        self.repo.seed_scan_schedule(base)
        self.repo.materialize_schedules(base + dt.timedelta(hours=1))
        self.assertTrue(self.ctx.repository.delete_schedule("nightly-scan"))
        self.assertEqual(self.repo.rows("task_schedules"), [])
        self.assertEqual(self.repo.rows("work_tasks"), [])
        with self.assertRaises(ValueError):
            capabilities.execute("schedule.delete", {"id": "nightly-scan"}, self.ctx)



if __name__ == "__main__":
    unittest.main()
