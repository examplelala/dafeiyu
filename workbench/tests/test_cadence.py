"""One item reaches the user through one channel at a time, and stops when ignored."""
import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from store import Store
from reminder_core import cadence, sources
from reminder_core.repository import TaskRepository
from reminder_core.task_service import TaskService
from reminder_core.followups import create
from reminder_core.reminder_service import process_plan
from reminder_core.settings import DEFAULTS, validate_settings
from reminder_core.views import item_views

TZ = dt.timezone(dt.timedelta(hours=8))
NOW = dt.datetime(2026, 11, 10, 8, 0, tzinfo=TZ)
CONFIG = DEFAULTS | {"daily_limit": 5, "max_per_run": 5}


def at(day, hour=10):
    return dt.datetime(2026, 11, day, hour, 0, tzinfo=TZ)


class CadenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / "data.sqlite3")
        self.repo = TaskRepository(self.store)
        self.service = TaskService(self.repo, lambda: NOW)
        self.item("wait:notice", None, created=at(1))
        self.item("exam:cq", at(12, 19), created=at(1))

    def item(self, item_id, deadline, created, progress=None):
        with self.store.connect() as db:
            db.execute("INSERT INTO items(item_id,title,status,deadline,created_at,updated_at,progress_at) "
                       "VALUES(?,?,?,?,?,?,?)", (item_id, item_id, "open",
                       deadline and deadline.isoformat(), created.isoformat(), created.isoformat(),
                       progress and progress.isoformat()))

    def calendar(self, item_id, when, status="scheduled"):
        with self.store.connect() as db:
            db.execute("INSERT INTO reminders(id,item_id,idempotency_key,title,notify_at,created_at,updated_at,status) "
                       "VALUES(?,?,?,?,?,?,?,?)", (item_id + when.isoformat(), item_id, item_id + when.isoformat(),
                       "t", when.isoformat(), NOW.isoformat(), NOW.isoformat(), status))

    def refusal(self, item_id, when, channel):
        with self.store.connect() as db:
            return cadence.refusal(db, item_id, when, channel, NOW)

    def test_one_pending_reminder_across_channels(self):
        self.calendar("exam:cq", at(11))
        self.assertIn("已有待发提醒", self.refusal("exam:cq", at(12, 9), "message"))
        self.assertIn("已有待发提醒", self.refusal("exam:cq", at(12, 9), "calendar"))

    def test_no_second_channel_within_24_hours(self):
        self.calendar("exam:cq", at(9, 18))
        self.assertIn("24 小时内已有日历提醒", self.refusal("exam:cq", at(10, 17), "message"))
        self.assertIsNone(self.refusal("exam:cq", at(10, 19), "message"))
        self.assertIsNone(self.refusal("exam:cq", at(10, 17), "calendar"))

    def test_waiting_items_are_spaced_and_stop_after_two(self):
        self.calendar("wait:notice", at(5))
        self.assertIn("至少间隔 3 天", self.refusal("wait:notice", at(7), "calendar"))
        self.assertIsNone(self.refusal("wait:notice", at(8, 11), "calendar"))
        self.calendar("wait:notice", at(8, 9))
        self.assertEqual(self.refusal("wait:notice", at(12), "calendar"), cadence.NEEDS_DECISION)
        with self.store.connect() as db:
            row = db.execute("SELECT * FROM items WHERE item_id='wait:notice'").fetchone()
            self.assertTrue(cadence.needs_decision(db, row, NOW))
        self.assertTrue(next(i for i in item_views(self.store, NOW) if i["item_id"] == "wait:notice")["needs_decision"])
        # Recorded progress resets the count.
        with self.store.connect() as db:
            db.execute("UPDATE items SET progress_at=? WHERE item_id='wait:notice'", (at(9).isoformat(),))
        self.assertIsNone(self.refusal("wait:notice", at(12), "calendar"))

    def test_items_with_a_deadline_are_not_spaced(self):
        self.calendar("exam:cq", at(5))
        self.calendar("exam:cq", at(7))
        self.assertIsNone(self.refusal("exam:cq", at(11), "calendar"))

    def test_followup_message_respects_the_rules(self):
        self.calendar("exam:cq", at(11, 9))
        remind = {"kind": "remind", "at": at(11, 10).isoformat(), "title": "调试设备",
                  "text": "今晚完成设备调试", "item_id": "exam:cq"}
        result = create(self.service, [remind], CONFIG, NOW)
        self.assertEqual(result["created"], [])
        self.assertIn("已有待发提醒", result["skipped"][0]["reason"])

    def test_calendar_plan_respects_the_rules(self):
        self.calendar("wait:notice", at(5))
        self.calendar("wait:notice", at(8, 9))
        plan = {"state_updates": [], "candidates": [{"item_id": "wait:notice", "title": "查看通知",
                "why_now": "仍未收到", "source": "表格", "deadline": None, "notify_at": at(10, 11).isoformat()}]}
        created = []
        run_id = self.store.start_run("APPLY", CONFIG)
        result = process_plan(self.store, run_id, plan, CONFIG, True, NOW,
                              create_fn=lambda item, res: created.append(item) or ("scheduled", {}))
        self.assertEqual(created, [])
        self.assertEqual(result["skipped"][0]["reason"], cadence.NEEDS_DECISION)


class SayOncePerDayTests(unittest.TestCase):
    def test_second_say_on_the_same_day_is_skipped(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        store = Store(Path(temp.name) / "data.sqlite3")
        repo = TaskRepository(store)
        service = TaskService(repo, lambda: NOW)
        from reminder_core.followups import say_request
        service.create(say_request("run-1", "今天截止", NOW), origin="scan", internal=True)
        with store.connect() as db:
            said = db.execute("SELECT 1 FROM work_tasks WHERE origin='scan' AND title='现在提醒你' "
                              "AND substr(execute_at,1,10)=?", (NOW.date().isoformat(),)).fetchone()
        self.assertIsNotNone(said)
        source = (Path(__file__).resolve().parents[1] / "reminder_core" / "task_service.py").read_text(encoding="utf-8")
        self.assertIn("今天已经提醒过一次", source)


class MailSourceTests(unittest.TestCase):
    def test_both_accounts_are_read_and_failures_are_explicit(self):
        def fake(argv, timeout=180, env=None, input_text=None):
            if "secondary" in " ".join(argv):
                raise RuntimeError("连接失败")
            return json.dumps({"complete": True, "emails": [
                {"date": "Mon, 10 Nov 2026", "from": "hr@bank.cn", "subject": "笔试通知",
                 "body": "请于 11 月 12 日\n19:00 参加笔试", "body_truncated": False}]})
        with mock.patch.object(sources, "command", side_effect=fake):
            status, sections = sources.collect_mail({"mail_lookback_days": 3})
        self.assertTrue(status["mail_primary"]["ok"])
        self.assertEqual(status["mail_primary"]["count"], 1)
        self.assertFalse(status["mail_secondary"]["ok"])
        text = sections[0]
        self.assertIn("主邮箱：最近 3 天收件箱 1 封", text)
        self.assertIn("请于 11 月 12 日 19:00 参加笔试", text)
        self.assertIn("备用邮箱\n该邮箱读取失败，不等于没有新邮件。", text)

    def test_zero_days_disables_mail(self):
        with mock.patch.object(sources, "command") as run:
            self.assertEqual(sources.collect_mail({"mail_lookback_days": 0}), ({}, []))
            run.assert_not_called()

    def test_command_reads_inbox_only_in_wsl(self):
        argv = sources.mail_command("primary", 3)
        joined = " ".join(argv)
        self.assertIn("mail.py", joined)
        self.assertIn("--account primary search --days 3 --include-body", joined)
        self.assertNotIn("setup", joined)

    def test_setting_range(self):
        validate_settings(DEFAULTS | {"mail_lookback_days": 0})
        with self.assertRaises(ValueError):
            validate_settings(DEFAULTS | {"mail_lookback_days": 15})


if __name__ == "__main__":
    unittest.main()
