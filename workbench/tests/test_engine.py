import ast
import datetime as dt
import json
import os
import shlex
import subprocess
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
from core.channels import feishu as feishu_channel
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

    def test_fish_channel_uses_the_same_sender(self):
        self.create()
        self.worker.run_ready()
        marker = Path(self.repo.store.path).parent / "notify-channel.json"
        marker.write_text('{"channel":"fish"}', encoding="utf-8")
        self.addCleanup(lambda: marker.unlink(missing_ok=True))
        sender = FakeSender()
        NotificationDispatcher(self.repo, sender, self.clock).flush()
        self.assertEqual(sender.calls, 1)
        self.assertEqual(self.repo.rows("work_notifications")[0]["status"], "sent")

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

    def test_real_sender_ambiguous_responses_are_not_retried(self):
        config = {"enabled": True, "profile": "test", "chat_id": "oc_original"}
        cases = (
            subprocess.TimeoutExpired("mock-cli", 45),
            subprocess.CompletedProcess([], 0, "unreadable response", ""),
            subprocess.CompletedProcess([], 0, '{"ok":true,"data":[1]}', ""),
        )
        for response in cases:
            with self.subTest(response=type(response).__name__, output=getattr(response, "stdout", None)):
                task = self.create()
                self.worker.run_ready()
                invoke_options = ({"side_effect": response} if isinstance(response, Exception)
                                  else {"return_value": response})
                with patch.object(feishu_channel, "load_config", return_value=config), \
                     patch.object(feishu_channel, "_invoke", **invoke_options) as invoke:
                    dispatcher = NotificationDispatcher(self.repo, clock=self.clock)
                    dispatcher.flush()
                    self.time += dt.timedelta(minutes=3)
                    dispatcher.flush()
                invoke.assert_called_once()
                notification = next(n for n in self.repo.rows("work_notifications")
                                    if n["task_id"] == task["id"])
                self.assertEqual(notification["status"], "unknown")
                self.assertEqual(notification["recipient"], "oc_original")

    def test_oauth_failure_retries_delivery_with_the_same_key_without_rerunning_task(self):
        task=self.create();self.worker.run_ready()
        config={'enabled':True,'profile':'test','chat_id':'oc_original','route_path':Path(self.temp.name)/'routes.sqlite3'}
        error={'ok':False,'error':{'type':'network','subtype':'timeout','message':'Post "https://accounts.feishu.cn/oauth/v3/token": dial tcp: lookup accounts.feishu.cn: i/o timeout'}}
        responses=[subprocess.CompletedProcess([],1,json.dumps(error),''),
                   subprocess.CompletedProcess([],0,'{"ok":true,"data":{"message_id":"om_recovered"}}','')]
        with patch.object(feishu_channel,'load_config',return_value=config), patch.object(feishu_channel,'_invoke',side_effect=responses) as invoke:
            dispatcher=NotificationDispatcher(self.repo,clock=self.clock)
            dispatcher.flush()
            self.assertEqual(self.repo.rows('work_notifications')[0]['status'],'retry')
            self.time+=dt.timedelta(minutes=3);dispatcher.flush()
        self.assertEqual(self.repo.rows('work_notifications')[0]['status'],'sent')
        self.assertEqual(self.executor.calls,1)
        commands=[call.args[0] for call in invoke.call_args_list]
        self.assertEqual(commands[0],commands[1])
        self.assertEqual(self.repo.get(task['id'])['status'],'completed')

    def test_real_sender_missing_cli_can_retry_without_reexecuting_task(self):
        task = self.create()
        self.worker.run_ready()
        config = {"enabled": True, "profile": "test", "chat_id": "oc_original"}
        response = subprocess.CompletedProcess([], 0, '{"ok":true,"data":{"message_id":"om_sent"}}', "")
        with patch.object(feishu_channel, "load_config", return_value=config), \
             patch.object(feishu_channel, "_invoke", side_effect=[FileNotFoundError("mock-cli"), response]) as invoke:
            dispatcher = NotificationDispatcher(self.repo, clock=self.clock)
            dispatcher.flush()
            self.assertEqual(self.repo.rows("work_notifications")[0]["status"], "retry")
            self.time += dt.timedelta(minutes=3)
            dispatcher.flush()
        self.assertEqual(invoke.call_count, 2)
        self.assertEqual(self.executor.calls, 1)
        notification = self.repo.rows("work_notifications")[0]
        self.assertEqual(notification["task_id"], task["id"])
        self.assertEqual(notification["status"], "sent")

    def test_real_sender_stops_if_binding_changes_after_recipient_check(self):
        self.create()
        self.worker.run_ready()
        original = {"enabled": True, "profile": "test", "chat_id": "oc_original"}
        changed = original | {"chat_id": "oc_other"}
        with patch.object(feishu_channel, "load_config", side_effect=[original, changed]), \
             patch.object(feishu_channel, "_invoke") as invoke:
            NotificationDispatcher(self.repo, clock=self.clock).flush()
        invoke.assert_not_called()
        notification = self.repo.rows("work_notifications")[0]
        self.assertEqual(notification["status"], "unknown")
        self.assertEqual(notification["recipient"], "oc_original")

    def test_real_sender_sends_with_the_validated_binding_snapshot(self):
        self.create()
        self.worker.run_ready()
        original = {"enabled": True, "profile": "test", "chat_id": "oc_original"}
        changed = original | {"chat_id": "oc_other"}
        response = subprocess.CompletedProcess([], 0, '{"ok":true,"data":{"message_id":"om_sent"}}', "")
        with patch.object(feishu_channel, "load_config", side_effect=[original, original, changed]) as load, \
             patch.object(feishu_channel, "_invoke", return_value=response) as invoke:
            NotificationDispatcher(self.repo, clock=self.clock).flush()
        self.assertEqual(load.call_count, 2)
        argv = invoke.call_args.args[0]
        if argv[0] == "wsl.exe":
            argv = shlex.split(argv[-1])[1:]
        self.assertEqual(argv[argv.index("--chat-id") + 1], "oc_original")
        notification = self.repo.rows("work_notifications")[0]
        self.assertEqual(notification["recipient"], "oc_original")
        self.assertEqual(notification["message_id"], "om_sent")
        self.assertEqual(notification["status"], "sent")

    def test_scheduled_scan_failure_retries_after_thirty_minutes_then_stops(self):
        self.repo.seed_scan_schedule(self.time - dt.timedelta(days=1))
        # Preview keeps the real scheduling/worker lifecycle without external writes.
        with self.store.connect() as db:
            db.execute("UPDATE task_schedules SET params=? WHERE id='nightly-scan'",
                       (json.dumps({"apply": False}),))
        self.scheduler.tick()
        task = self.repo.rows("work_tasks")[0]
        executor = FakeExecutor(ExecutionResult(False, error="gateway down"))
        worker = Worker(self.repo, self.service, ExecutorRegistry({"scan": executor}), self.clock)
        worker.run_ready()
        failed = self.repo.get(task["id"])
        self.assertEqual(failed["status"], "retry")
        self.assertEqual(failed["attempts"], 1)
        self.assertEqual(failed["execute_at"], (self.time + dt.timedelta(minutes=30)).isoformat(timespec="seconds"))
        self.time += dt.timedelta(minutes=29)
        self.scheduler.tick()
        worker.run_ready()
        self.assertEqual(executor.calls, 1)
        self.time += dt.timedelta(minutes=1)
        self.scheduler.tick()
        worker.run_ready()
        failed = self.repo.get(task["id"])
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["attempts"], 2)
        self.time += dt.timedelta(hours=1)
        self.scheduler.tick()
        worker.run_ready()
        self.assertEqual(executor.calls, 2)
        self.assertEqual(len(self.repo.rows("work_runs")), 2)
        self.assertFalse(self.repo.rows("work_notifications"))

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
        task = self.service.create({"title": "扫描失败", "action": "scan", "apply": False, "max_attempts": 1}, internal=True)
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
