import ast
import datetime as dt
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from store import Store, TZ, DEFAULTS
from progress import record_progress
from reminder_core.contracts import ExecutionResult, Receipt
from reminder_core.repository import TaskRepository
from reminder_core.scheduler import Scheduler
from reminder_core.task_service import TaskService
from reminder_core.worker import Worker
from reminder_core.notifier import NotificationDispatcher, SendError
from reminder_core.executors import ExecutorRegistry, QueryExecutor, ScanExecutor
from reminder_core.web_fetcher import public_url, Redirects

STAMP = dt.datetime(2026, 10, 26, 12, tzinfo=TZ)


class FakeExecutor:
    def __init__(self, result=None, callback=None):
        self.calls = 0
        self.result = result or ExecutionResult(True, {"status": "found", "summary": "已找到正式公告", "checked_at": STAMP.isoformat(), "sources": [{"url": "https://example.com/jobs"}]})
        self.callback = callback

    def execute(self, params):
        self.calls += 1
        if self.callback:
            self.callback()
        return self.result


class FakeSender:
    def __init__(self, error=None):
        self.calls = 0
        self.error = error

    def resolve_self(self):
        return "self-user"

    def send(self, notification):
        self.calls += 1
        if self.error:
            error, self.error = self.error, None
            raise error
        return Receipt("message-one", notification.recipient)


class TestTaskEngine(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / "data.sqlite3")
        self.repo = TaskRepository(self.store)
        self.time = STAMP
        self.clock = lambda: self.time
        self.service = TaskService(self.repo, self.clock)
        self.scheduler = Scheduler(self.repo, self.clock)
        self.executor = FakeExecutor()
        self.worker = Worker(self.repo, self.service, ExecutorRegistry({"query": self.executor}), self.clock)

    def create(self, **kwargs):
        return self.service.create({"title": "查询招聘公告", "action": "query", "question": "是否发布正式招聘公告？", "sources": ["https://example.com/jobs"], **kwargs})

    def test_immediate_and_delayed_share_same_executor(self):
        immediate = self.create()
        delayed = self.create(execute_at=(STAMP + dt.timedelta(hours=1)).isoformat())
        self.assertEqual(immediate["status"], "ready")
        self.assertEqual(delayed["status"], "pending")
        self.worker.run_ready()
        self.assertEqual(self.executor.calls, 1)
        self.time += dt.timedelta(hours=1)
        self.scheduler.tick()
        self.worker.run_ready()
        self.assertEqual(self.executor.calls, 2)

    def test_scheduler_dispatches_without_execution_or_delivery(self):
        task = self.create(execute_at=(STAMP + dt.timedelta(minutes=1)).isoformat())
        self.time += dt.timedelta(minutes=1)
        first = self.scheduler.tick()
        second = self.scheduler.tick()
        self.assertEqual(first["ready"], 1)
        self.assertEqual(second["ready"], 0)
        self.assertEqual(self.repo.get(task["id"])["status"], "ready")
        self.assertEqual(self.executor.calls, 0)
        self.assertFalse(self.repo.rows("work_notifications"))

    def test_executor_and_notifier_are_independent(self):
        task = self.create()
        self.worker.run_ready()
        sender = FakeSender()
        self.assertEqual(sender.calls, 0)
        self.assertEqual(self.repo.get(task["id"])["status"], "completed")
        self.assertEqual(self.repo.rows("work_notifications")[0]["status"], "pending")
        NotificationDispatcher(self.repo, sender, self.clock).flush()
        self.assertEqual(sender.calls, 1)
        self.assertEqual(self.repo.rows("work_notifications")[0]["message_id"], "message-one")

    def test_fish_channel_redirects_without_sending_duplicate(self):
        self.create()
        self.worker.run_ready()
        marker = Path(self.repo.store.path).parent / "notify-channel.json"
        marker.write_text('{"channel":"fish"}', encoding="utf-8")
        self.addCleanup(lambda: marker.unlink(missing_ok=True))
        sender = FakeSender()
        result = NotificationDispatcher(self.repo, sender, self.clock).flush()
        self.assertEqual(sender.calls, 0)
        row = self.repo.rows("work_notifications")[0]
        self.assertEqual(row["status"], "redirected")
        self.assertEqual(result["redirected"], [row["id"]])

    def test_send_failure_reuses_result_without_querying_again(self):
        self.create()
        self.worker.run_ready()
        sender = FakeSender(SendError("temporarily rejected"))
        dispatcher = NotificationDispatcher(self.repo, sender, self.clock)
        dispatcher.flush()
        self.assertEqual(self.repo.rows("work_notifications")[0]["status"], "retry")
        self.time += dt.timedelta(minutes=3)
        dispatcher.flush()
        self.assertEqual(sender.calls, 2)
        self.assertEqual(self.executor.calls, 1)
        self.assertEqual(self.repo.rows("work_notifications")[0]["status"], "sent")

    def test_unknown_send_does_not_automatically_repeat(self):
        self.create()
        self.worker.run_ready()
        sender = FakeSender(SendError("response lost", uncertain=True))
        dispatcher = NotificationDispatcher(self.repo, sender, self.clock)
        dispatcher.flush()
        self.time += dt.timedelta(days=1)
        dispatcher.flush()
        self.assertEqual(sender.calls, 1)
        self.assertEqual(self.repo.rows("work_notifications")[0]["status"], "unknown")

    def test_query_retries_then_reports_failure_once(self):
        self.executor.result = ExecutionResult(False, {"status": "failed", "summary": "查询失败"}, error="offline", retryable=True)
        task = self.create()
        self.worker.run_ready()
        self.assertEqual(self.repo.get(task["id"])["status"], "retry")
        self.assertFalse(self.repo.rows("work_notifications"))
        self.time += dt.timedelta(minutes=2)
        self.scheduler.tick()
        self.worker.run_ready()
        self.assertEqual(self.repo.get(task["id"])["status"], "failed")
        self.assertEqual(len(self.repo.rows("work_notifications")), 1)
        self.assertIn("查询未成功", self.repo.rows("work_notifications")[0]["text"])

    def test_request_idempotency_survives_later_time(self):
        first = self.create(request_key="same-request")
        self.time += dt.timedelta(days=2)
        second = self.create(request_key="same-request")
        self.assertEqual(first["id"], second["id"])
        with self.assertRaises(ValueError):
            self.create(request_key="same-request", question="another question")

    def test_cancelled_ready_task_is_never_executed(self):
        task = self.create()
        self.service.cancel(task["id"])
        self.worker.run_ready()
        self.assertEqual(self.executor.calls, 0)

    def test_paused_task_can_be_cancelled(self):
        task = self.create()
        with self.store.connect() as db:
            db.execute("UPDATE work_tasks SET status='paused' WHERE id=?", (task["id"],))
        self.service.cancel(task["id"])
        self.assertEqual(self.repo.get(task["id"])["status"], "cancelled")

    def test_legacy_scan_uses_executor_and_preserves_history(self):
        collector = lambda config: ({"tasks": {"ok": True}, "calendar": {"ok": True}}, "测试上下文")
        planner = lambda context, config: ({"candidates": [], "state_updates": []}, .01, "{}")
        registry = ExecutorRegistry({"scan": ScanExecutor(collector, planner)})
        task = self.service.create({"title": "扫描预览", "action": "scan", "apply": False}, internal=True)
        with patch("reminder_core.executors.BASE", Path(self.temp.name)):
            Worker(self.repo, self.service, registry, self.clock).run_ready()
        finished = self.repo.get(task["id"])
        self.assertEqual(finished["status"], "completed", finished.get("error"))
        self.assertTrue(finished["result"]["legacy_run_id"])
        self.assertEqual(self.store.list_rows("runs")[0]["status"], "completed")
        self.assertFalse(self.repo.rows("work_notifications"))

    def test_failed_legacy_scan_preserves_run_reference(self):
        registry = ExecutorRegistry({"scan": FakeExecutor(ExecutionResult(False, error="读取失败"))})
        task = self.service.create({"title": "扫描失败", "action": "scan", "apply": False}, internal=True)
        Worker(self.repo, self.service, registry, self.clock).run_ready()
        finished = self.repo.get(task["id"])
        self.assertEqual(finished["status"], "failed")
        self.assertTrue(finished["result"]["legacy_run_id"])
        self.assertEqual(self.store.list_rows("runs")[0]["status"], "failed")

    def test_cancelled_scan_does_not_apply_plan(self):
        task = self.service.create({"title": "取消扫描", "action": "scan", "apply": False}, internal=True)
        executor = FakeExecutor(ExecutionResult(True, {"plan": {"candidates": [], "state_updates": []}}),
                                callback=lambda: self.service.cancel(task["id"]))
        registry = ExecutorRegistry({"scan": executor})
        with patch.object(self.service, "_apply_scan") as apply_scan:
            Worker(self.repo, self.service, registry, self.clock).run_ready()
        apply_scan.assert_not_called()
        self.assertEqual(self.store.list_rows("runs")[0]["status"], "cancelled")

    def test_cancel_in_flight_discards_notification(self):
        task = self.create()
        self.executor.callback = lambda: self.service.cancel(task["id"])
        self.worker.run_ready()
        self.assertEqual(self.repo.get(task["id"])["status"], "cancelled")
        self.assertFalse(self.repo.rows("work_notifications"))

    def test_completed_item_cancels_queued_work_and_unsent_result(self):
        self.store.upsert_item({"item_id": "job:one", "title": "招聘进展", "source": "用户"})
        queued = self.create(item_id="job:one", execute_at=(STAMP+dt.timedelta(hours=1)).isoformat())
        self.create(item_id="job:one")
        self.worker.run_ready()
        record_progress(self.store, {"item_id": "job:one", "action": "complete", "evidence": "我已经处理完了", "source": "test", "observed_at": STAMP.isoformat()}, True, stamp=STAMP)
        self.assertEqual(self.repo.get(queued["id"])["status"], "cancelled")
        self.assertEqual(self.repo.rows("work_notifications")[0]["status"], "cancelled")

    def test_deferral_updates_execution_time_and_blocks_old_run(self):
        self.store.upsert_item({"item_id": "job:one", "title": "招聘进展", "source": "用户"})
        task = self.create(item_id="job:one")
        until = STAMP + dt.timedelta(hours=1)
        record_progress(self.store, {"item_id": "job:one", "action": "postpone", "evidence": "一个小时以后再看", "source": "test", "observed_at": STAMP.isoformat(), "not_before": until.isoformat()}, True, stamp=STAMP)
        self.worker.run_ready()
        self.assertEqual(self.executor.calls, 0)
        self.time = until
        self.store.release_deferrals(self.time)
        self.scheduler.tick()
        self.worker.run_ready()
        self.assertEqual(self.executor.calls, 1)
        self.assertEqual(self.repo.get(task["id"])["status"], "completed")

    def test_expired_task_reports_without_running_query(self):
        task = self.create(execute_at=(STAMP+dt.timedelta(minutes=1)).isoformat(), expires_at=(STAMP+dt.timedelta(minutes=2)).isoformat())
        self.time += dt.timedelta(hours=1)
        self.scheduler.tick()
        self.worker.run_ready()
        self.assertEqual(self.executor.calls, 0)
        self.assertEqual(self.repo.get(task["id"])["status"], "expired")
        self.assertIn("错过执行窗口", self.repo.rows("work_notifications")[0]["text"])

    def test_lost_worker_claim_recovery_prevents_stale_result_overwrite(self):
        task = self.create()
        stale = self.repo.claim(self.time)
        self.time += dt.timedelta(minutes=46)
        self.scheduler.tick()
        self.worker.run_ready()
        self.service.finish(stale, {}, self.executor.result)
        self.assertEqual(self.repo.get(task["id"])["status"], "completed")
        self.assertEqual(len(self.repo.rows("work_notifications")), 1)

    def test_daily_schedule_is_coalesced_and_materialized_once(self):
        self.repo.seed_scan_schedule(self.time)
        self.time += dt.timedelta(days=3)
        self.scheduler.tick()
        self.scheduler.tick()
        rows = self.repo.rows("work_tasks")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["action"], "scan")
        self.assertFalse(rows[0]["notify"])

    def test_no_notification_when_save_only_requested(self):
        self.create(notify=False)
        self.worker.run_ready()
        self.assertFalse(self.repo.rows("work_notifications"))

    def test_current_recipient_must_match_pinned_recipient(self):
        self.create()
        self.worker.run_ready()
        with self.store.connect() as db:
            db.execute("UPDATE work_notifications SET recipient='another-user'")
        sender = FakeSender()
        NotificationDispatcher(self.repo, sender, self.clock).flush()
        self.assertEqual(sender.calls, 0)
        self.assertEqual(self.repo.rows("work_notifications")[0]["status"], "unknown")

    def test_scheduler_dependency_boundary(self):
        source = (Path(__file__).resolve().parents[1]/'reminder_core/scheduler.py').read_text()
        imports = [n.module or '' for n in ast.walk(ast.parse(source)) if isinstance(n, ast.ImportFrom)]
        self.assertFalse(any(any(x in name for x in ('executors','notifier','subprocess','urllib','model_adapter')) for name in imports))


class FakeFetcher:
    def __init__(self, fail=None):
        self.fail = fail or []

    def fetch(self, url):
        if url in self.fail:
            raise RuntimeError('source unavailable')
        return {'url':url,'final_url':url,'fetched_at':STAMP.isoformat(),'text':'官方页面正文'}


class TestQueryExecution(unittest.TestCase):
    def test_sources_and_checked_time_are_retained(self):
        model = lambda *args: json.dumps({'subtype':'success','structured_output':{'status':'found','summary':'发现公告'},'total_cost_usd':.1})
        result = QueryExecutor(FakeFetcher(),model).execute({'question':'有公告吗','sources':['https://example.com'],'config':DEFAULTS})
        self.assertTrue(result.ok)
        self.assertEqual(result.payload['sources'][0]['url'],'https://example.com')
        self.assertEqual(result.cost_usd,.1)

    def test_failed_collection_cannot_mean_not_found(self):
        def forbidden(*args):
            self.fail('model should not run')
        result=QueryExecutor(FakeFetcher(['https://example.com']),forbidden).execute({'question':'有公告吗','sources':['https://example.com'],'config':DEFAULTS})
        self.assertFalse(result.ok)
        self.assertEqual(result.payload['status'],'failed')

    def test_incomplete_sources_make_negative_result_uncertain(self):
        model=lambda *args: json.dumps({'subtype':'success','result':json.dumps({'status':'not_found','summary':'未找到'})})
        result=QueryExecutor(FakeFetcher(['https://failed.example']),model).execute({'question':'有公告吗','sources':['https://example.com','https://failed.example'],'config':DEFAULTS})
        self.assertTrue(result.ok)
        self.assertEqual(result.payload['status'],'uncertain')

    def test_private_sources_and_private_redirects_are_rejected(self):
        addresses=[(2,1,6,'',('127.0.0.1',80))]
        with patch('reminder_core.web_fetcher.socket.getaddrinfo',return_value=addresses):
            with self.assertRaises(ValueError): public_url('http://example.com')
            with self.assertRaises(ValueError): Redirects().redirect_request(None,None,302,'',{},'http://127.0.0.1')


if __name__=='__main__':
    unittest.main()
