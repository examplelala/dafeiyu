import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from store import Store, execution_lock
from reminder_core.autocontinue import AutoContinue, MODEL, claude_command, execute_turn, run_loop, kick_auto, turn_prompt


class TestAutoContinue(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.store = Store(self.base / "test.sqlite3")
        self.manager = AutoContinue(self.store)

    def create(self, **fields):
        return self.manager.create({"title": "论文推进", "prompt": "检查并推进工作", "cwd": str(self.base), "judge_enabled": False, **fields})

    def test_same_session_and_model_across_turns_and_settings_changes(self):
        task = self.create(max_rounds=2)
        self.manager.start(task["id"])
        calls = []
        def execute(manager, current, turn_id):
            calls.append(claude_command(current, "claude"))
            manager.update(current["id"], initialized=1)
            self.store.save_settings({"model": "some:other-model"})
            return {"result": "已执行", "cost": .01}
        # Ignore the inter-turn wait in a deterministic, offline test.
        import reminder_core.autocontinue as module
        real_finish = self.manager.finish_turn
        def finish(*args, **kwargs):
            real_finish(*args, **kwargs)
            self.manager.update(task["id"], next_at=None)
        with patch.object(self.manager, "finish_turn", side_effect=finish):
            run_loop(self.manager, task["id"], execute)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0][-2:], ["--session-id", task["session_id"]])
        self.assertEqual(calls[1][-2:], ["--resume", task["session_id"]])
        for argv in calls:
            self.assertEqual(argv[argv.index("--model")+1], MODEL)
            for flag in ("--no-session-persistence", "--fork-session", "--fallback-model"):
                self.assertNotIn(flag, argv)
        self.assertEqual(self.manager.get(task["id"])["status"], "completed")
        self.assertEqual([r["status"] for r in self.manager.snapshot()["turns"]], ["completed", "completed"])

    def test_stop_during_execution_does_not_schedule_another_turn(self):
        task = self.create()
        self.manager.start(task["id"])
        def execute(manager, current, turn_id):
            manager.stop(current["id"])
            return {"result": "本轮结束"}
        run_loop(self.manager, task["id"], execute)
        current = self.manager.get(task["id"])
        self.assertEqual(current["status"], "paused")
        self.assertEqual(current["rounds"], 1)
        self.assertIsNone(current["worker_pid"])

    def test_failures_keep_session_and_retry_delay(self):
        session = str(uuid.uuid4())
        task = self.create(session_id=session)
        self.manager.start(task["id"])
        turn = self.manager.begin_turn(task["id"])
        self.manager.finish_turn(task["id"], turn, error="接口超时")
        current = self.manager.get(task["id"])
        self.assertEqual(current["status"], "running")
        self.assertEqual(current["failures"], 1)
        self.assertTrue(current["next_at"])
        self.assertEqual(claude_command(current, "claude")[-2:], ["--resume", session])
        self.manager.stop(task["id"])
        self.manager.start(task["id"])
        self.assertEqual(self.manager.get(task["id"])["session_id"], session)

    def test_invalid_requests_and_duplicate_session_rejected(self):
        for fields in ({"model": "another"}, {"cwd": "relative"}, {"session_id": "latest"},
                       {"max_rounds": True}, {"max_rounds": 0}, {"max_rounds": -1},
                       {"interval_seconds": 0}, {"budget_usd": float("nan")}):
            with self.assertRaises(ValueError):
                self.create(**fields)
        task = self.create()
        with self.assertRaises(ValueError):
            self.create(session_id=task["session_id"])

    def run_without_wait(self, task_id, executor):
        finish = self.manager.finish_turn
        def immediate(*args, **kwargs):
            finish(*args, **kwargs)
            self.manager.update(task_id, next_at=None)
        with patch.object(self.manager, "finish_turn", side_effect=immediate):
            run_loop(self.manager, task_id, executor)

    def test_legacy_pause_marker_does_not_stop_fixed_batch(self):
        task = self.create(max_rounds=3)
        self.manager.start(task["id"])
        self.run_without_wait(task["id"], lambda *args: {"result": "本轮进展：已验证。\n下一步：继续。\n[[AUTO_PAUSE]]"})
        current = self.manager.get(task["id"])
        self.assertEqual(current["status"], "completed")
        self.assertEqual(current["rounds"], 3)
        self.assertEqual(len(self.manager.snapshot()["turns"]), 3)

    def test_completed_task_can_run_another_batch_in_same_session(self):
        task = self.create(max_rounds=1, budget_usd=0)
        self.manager.start(task["id"])
        self.run_without_wait(task["id"], lambda *args: {"result": "完成本轮"})
        task = self.manager.start(task["id"], rounds=2)
        self.assertEqual((task["batch_start_round"], task["max_rounds"]), (1, 3))
        self.manager.start(task["id"], rounds=8)  # A duplicate start must not extend a running batch.
        self.assertEqual(self.manager.get(task["id"])["max_rounds"], 3)
        self.run_without_wait(task["id"], lambda *args: {"result": "新批次产物"})
        current = self.manager.get(task["id"])
        self.assertEqual(current["session_id"], task["session_id"])
        self.assertEqual((current["rounds"], current["status"]), (3, "completed"))
        self.assertNotIn("--max-budget-usd", claude_command(current, "claude"))

    def test_failure_counts_towards_finite_batch(self):
        task = self.create(max_rounds=2)
        self.manager.start(task["id"])
        self.run_without_wait(task["id"], lambda *args: {"error": "模拟接口故障"})
        current = self.manager.get(task["id"])
        self.assertEqual((current["rounds"], current["status"]), (2, "completed"))
        self.assertEqual([t["status"] for t in self.manager.snapshot()["turns"]], ["failed", "failed"])

    def test_legacy_unlimited_task_gets_bound_without_resuming(self):
        task = self.create()
        self.manager.update(task["id"], rounds=21)
        with self.store.connect() as db:
            db.execute("UPDATE auto_tasks SET max_rounds=0 WHERE id=?", (task["id"],))
            schema = db.execute("SELECT sql FROM sqlite_master WHERE name='auto_tasks'").fetchone()[0]
        # Reconstruct the original schema to exercise the additive migration.
        legacy_store = Store(self.base / "legacy.sqlite3")
        with legacy_store.connect() as db:
            db.execute(schema.replace("batch_start_round INTEGER NOT NULL DEFAULT 0,", ""))
            columns = [r[1] for r in db.execute("PRAGMA table_info(auto_tasks)")]
            original = self.manager.get(task["id"])
            db.execute("INSERT INTO auto_tasks (" + ",".join(columns) + ") VALUES (" + ",".join("?" for _ in columns) + ")", [original[k] for k in columns])
        manager = AutoContinue(legacy_store)
        migrated = manager.get(task["id"])
        self.assertEqual((migrated["status"], migrated["rounds"]), ("paused", 21))
        self.assertEqual((migrated["batch_start_round"], migrated["max_rounds"]), (21, 26))
        self.assertEqual(migrated["session_id"], task["session_id"])

    def test_each_turn_requires_progress_and_next_step_over_old_pause_rules(self):
        task = self.create(continuation="无工作时输出 [[AUTO_PAUSE]]", max_rounds=2)
        self.manager.start(task["id"])
        self.manager.begin_turn(task["id"])
        self.manager.update(task["id"], initialized=1)
        prompt = turn_prompt(self.manager.get(task["id"]))
        self.assertIn("1/2", prompt)
        self.assertIn("本轮进展、验收结果、下一步", prompt)
        self.assertIn("约定已废止", prompt)
        self.assertIn("不能改写原目标、约束或授权", prompt)
        for value in (0, -1, True, 1.5, 1000001):
            with self.assertRaises(ValueError):
                self.manager.start(task["id"], rounds=value)

    def test_lock_prevents_duplicate_workers(self):
        task = self.create()
        self.manager.start(task["id"])
        with execution_lock(self.manager.state_dir(task["id"])):
            with patch("reminder_core.autocontinue.subprocess.Popen") as launch:
                self.assertIsNone(kick_auto(self.manager, task["id"]))
                run_loop(self.manager, task["id"], lambda *args: self.fail("duplicate execution"))
                launch.assert_not_called()

    def test_real_subprocess_stream_and_mid_turn_cancellation(self):
        # Real local process, no model/network: validates log draining and stop.
        task = self.create(max_rounds=1)
        self.manager.start(task["id"])
        turn_id = self.manager.begin_turn(task["id"])
        task = self.manager.get(task["id"])
        script = self.base / "fake_claude.py"
        script.write_text("import json,sys\nsys.stdin.read()\n"
                          "print(json.dumps({'type':'system','subtype':'init','model':" + repr(MODEL) + ", 'session_id':" + repr(task["session_id"]) + "}),flush=True)\n"
                          "print(json.dumps({'type':'result','subtype':'success','result':'persisted answer','total_cost_usd':.02}),flush=True)\n", encoding="utf-8")
        with patch("reminder_core.autocontinue.claude_environment", return_value=os.environ.copy()), \
             patch("reminder_core.autocontinue.claude_executable", return_value="unused"), \
             patch("reminder_core.autocontinue.claude_command", return_value=[sys.executable, str(script)]):
            result = execute_turn(self.manager, task, turn_id)
            self.assertEqual(result["result"], "persisted answer")
            with self.store.connect() as db:
                events = [dict(r) for r in db.execute('SELECT * FROM execution_events WHERE run_key=? ORDER BY seq', ('auto:' + turn_id,))]
            self.assertEqual([event['title'] for event in events], ['启动执行后端', '启动执行后端', '执行后端已连接', '执行后端返回'])
            self.assertEqual(events[-1]['status'], 'completed')
            self.assertEqual(self.manager.get(task["id"])["initialized"], 1)
            script.write_text("import sys,time\nsys.stdin.read()\ntime.sleep(60)\n", encoding="utf-8")
            import threading
            timer = threading.Timer(.3, self.manager.stop, (task["id"],))
            timer.start()
            try:
                outcome = execute_turn(self.manager, task, str(uuid.uuid4()))
                self.assertTrue(outcome["cancelled"])
            finally:
                timer.join()

    def test_orphaned_live_child_prevents_overlapping_session(self):
        task = self.create()
        self.manager.start(task['id'])
        self.manager.update(task['id'], child_pid=os.getpid())
        with patch('reminder_core.autocontinue.subprocess.Popen') as launch:
            self.assertIsNone(kick_auto(self.manager, task['id']))
            run_loop(self.manager, task['id'], lambda *args: self.fail('overlapping session'))
            launch.assert_not_called()
        self.manager.stop(task['id'])
        with self.assertRaisesRegex(ValueError, '正在停止'):
            self.manager.start(task['id'])

    def test_wrong_model_result_is_rejected(self):
        task = self.create()
        self.manager.start(task["id"])
        turn_id = self.manager.begin_turn(task["id"])
        script = self.base / "fake_wrong_model.py"
        script.write_text("import json,sys\nsys.stdin.read()\nprint(json.dumps({'type':'system','subtype':'init','model':'other-model'}),flush=True)\n", encoding="utf-8")
        with patch("reminder_core.autocontinue.claude_environment", return_value=os.environ.copy()), \
             patch("reminder_core.autocontinue.claude_executable", return_value="unused"), \
             patch("reminder_core.autocontinue.claude_command", return_value=[sys.executable, str(script)]):
            with self.assertRaisesRegex(RuntimeError, "模型不一致"):
                execute_turn(self.manager, task, turn_id)


if __name__ == "__main__":
    unittest.main()
