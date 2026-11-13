"""Planner follow-ups: validation, task shape, idempotency."""
import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from store import Store
from reminder_core.repository import TaskRepository
from reminder_core.task_service import TaskService
from reminder_core.followups import create, say_request, validate
from reminder_core.model_adapter import decode_plan

TZ = dt.timezone(dt.timedelta(hours=8))
BASE = dt.datetime(2026, 10, 30, 8, 0, tzinfo=TZ)
CONFIG = {"horizon_hours": 72, "notify_start_hour": 9, "notify_end_hour": 21, "min_lead_minutes": 60}

REMIND = {"kind": "remind", "at": "2026-10-30T10:00:00+08:00", "title": "交表",
          "text": "记得在 12:00 前提交"}
SEARCH = {"kind": "search", "at": "2026-10-31T09:00:00+08:00", "title": "复查公告",
          "question": "公告是否发布？", "sources": ["https://example.com/notice"]}


class ValidateTests(unittest.TestCase):
    def test_accepts_both_kinds(self):
        accepted, skipped = validate([REMIND, SEARCH], CONFIG, BASE)
        self.assertEqual([x["kind"] for x in accepted], ["remind", "search"])
        self.assertEqual(skipped, [])
        self.assertEqual(accepted[1]["sources"], ["https://example.com/notice"])

    def test_rejects_bad_times_and_sources(self):
        cases = [
            {**REMIND, "at": "2026-10-30T08:03:00+08:00"},
            {**REMIND, "at": "2026-10-30T22:30:00+08:00"},
            {**REMIND, "at": "2026-11-05T10:00:00+08:00"},
            {**SEARCH, "sources": ["http://localhost/x"]},
            {**SEARCH, "sources": []},
            {**REMIND, "kind": "call"},
            {**REMIND, "extra": 1},
        ]
        for case in cases:
            accepted, skipped = validate([case], CONFIG, BASE)
            self.assertEqual(accepted, [], case)
            self.assertEqual(len(skipped), 1, case)

    def test_limit_is_two(self):
        third = {**REMIND, "title": "第三条"}
        accepted, skipped = validate([REMIND, {**REMIND, "title": "第二条"}, third], CONFIG, BASE)
        self.assertEqual(len(accepted), 2)
        self.assertEqual(skipped[0]["index"], 2)

    def test_duplicates_are_dropped(self):
        accepted, skipped = validate([REMIND, REMIND], CONFIG, BASE)
        self.assertEqual(len(accepted), 1)
        self.assertEqual(len(skipped), 1)


class CreateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / "data.sqlite3")
        self.repo = TaskRepository(self.store)
        self.service = TaskService(self.repo, lambda: BASE)

    def test_remind_and_search_become_tasks(self):
        result = create(self.service, [REMIND, SEARCH], CONFIG, BASE)
        self.assertEqual(len(result["created"]), 2)
        self.assertEqual(result["skipped"], [])
        tasks = self.repo.rows("work_tasks")
        remind = next(t for t in tasks if t["action"] == "notify")
        search = next(t for t in tasks if t["action"] == "query")
        self.assertEqual(remind["execute_at"], "2026-10-30T10:00:00+08:00")
        self.assertEqual(remind["params"]["text"], "记得在 12:00 前提交")
        self.assertEqual(search["execute_at"], "2026-10-31T09:00:00+08:00")
        self.assertEqual(search["params"]["sources"], ["https://example.com/notice"])
        self.assertEqual(int(search["notify"]), 1)

    def test_rerun_is_idempotent(self):
        first = create(self.service, [REMIND], CONFIG, BASE)
        second = create(self.service, [REMIND], CONFIG, BASE)
        self.assertEqual(first["created"][0]["task_id"], second["created"][0]["task_id"])
        self.assertEqual(len(self.repo.rows("work_tasks")), 1)

    def test_followup_inherits_the_only_matching_candidate_item(self):
        with self.store.connect() as db:
            db.execute("INSERT INTO items(item_id,title,status,created_at,updated_at) VALUES(?,?,?,?,?)",
                       ("job:rcu", "复查四川农商联合银行2027校招正式公告及成都本部科技岗",
                        "open", BASE.isoformat(), BASE.isoformat()))
        followup = {**SEARCH, "title": "复查四川农商联合银行2027校招公告"}
        candidates = [{"item_id": "job:rcu", "title": "复查四川农商联合银行2027校招正式公告及成都本部科技岗"}]
        result = create(self.service, [followup], CONFIG, BASE, candidates=candidates)
        self.assertEqual(len(result["created"]), 1)
        task = self.repo.rows("work_tasks")[0]
        self.assertEqual(task["item_id"], "job:rcu")


class DedupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / "data.sqlite3")
        self.repo = TaskRepository(self.store)
        self.service = TaskService(self.repo, lambda: BASE)
        with self.store.connect() as db:
            db.execute("INSERT INTO items(item_id,title,status,created_at,updated_at) VALUES(?,?,?,?,?)",
                       ("job:icbc", "工行笔试", "open", BASE.isoformat(), BASE.isoformat()))

    def test_same_item_same_day_is_scheduled_once(self):
        first = {**REMIND, "item_id": "job:icbc"}
        second = {**REMIND, "title": "提交材料", "item_id": "job:icbc"}
        one = create(self.service, [first], CONFIG, BASE)
        two = create(self.service, [second], CONFIG, BASE)
        self.assertEqual(len(one["created"]), 1)
        self.assertEqual(two["created"], [])
        # The cross-channel cadence rule refuses it first: one pending reminder per item.
        self.assertIn("已有待发提醒", two["skipped"][0]["reason"])
        self.assertEqual(len(self.repo.rows("work_tasks")), 1)


class SayTests(unittest.TestCase):
    def test_say_becomes_an_immediate_notify_task(self):
        request = say_request("run-1", "今天 12 点前交表", BASE)
        self.assertEqual(request["action"], "notify")
        self.assertEqual(request["execute_at"], BASE.isoformat(timespec="seconds"))
        self.assertTrue(request["notify"])
        self.assertEqual(request["request_key"], say_request("run-1", "今天 12 点前交表", BASE)["request_key"])
        self.assertNotEqual(request["request_key"], say_request("run-2", "今天 12 点前交表", BASE)["request_key"])

    def test_empty_say_is_rejected(self):
        with self.assertRaises(ValueError):
            say_request("run-1", "   ", BASE)


class DecodeTests(unittest.TestCase):
    def test_say_is_optional(self):
        body = {"is_error": False, "subtype": "success",
                "structured_output": {"candidates": [], "state_updates": [], "say": "马上截止了"}}
        plan, _ = decode_plan(json.dumps(body))
        self.assertEqual(plan["say"], "马上截止了")
        body["structured_output"].pop("say")
        plan, _ = decode_plan(json.dumps(body))
        self.assertEqual(plan["say"], "")

    def test_followups_are_optional_and_normalised(self):
        body = {"is_error": False, "subtype": "success",
                "structured_output": {"candidates": [], "state_updates": [], "followups": [REMIND]}}
        plan, _ = decode_plan(json.dumps(body))
        self.assertEqual(len(plan["followups"]), 1)
        body["structured_output"].pop("followups")
        plan, _ = decode_plan(json.dumps(body))
        self.assertEqual(plan["followups"], [])

    def test_unknown_key_is_rejected(self):
        body = {"is_error": False, "subtype": "success",
                "structured_output": {"candidates": [], "state_updates": [], "extra": []}}
        with self.assertRaises(ValueError):
            decode_plan(json.dumps(body))


if __name__ == "__main__":
    unittest.main()
