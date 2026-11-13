import contextlib
import datetime as dt
import http.client
import io
import json
from pathlib import Path
import sys
import tempfile
import threading
import types
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import export_messages
import feishu
import runner
from serve import Console
from store import DEFAULTS, Store, TZ, execution_lock

STAMP = dt.datetime(2026, 10, 26, 3, tzinfo=TZ)


def item(key="job:one", due="2026-10-26T10:00:00+08:00"):
    return {"item_id": key, "title": "确认面试安排", "why_now": "用户 10 月 25 日明确表示需要确认", "source": "对话 2026-10-25T20:00:00+08:00", "deadline": None, "notify_at": due}


class TestStoreAndRunner(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.store = Store(self.base / "data.sqlite3")
        self.config = dict(DEFAULTS)
        self.run_id = self.store.start_run("APPLY", self.config)
        self.created = []

    def create(self, candidate, reservation):
        self.created.append(reservation)
        return "scheduled", {"event_id": "event_0", "url": "https://applink.feishu.cn/example"}

    def process(self, candidates, apply=True, create=None, updates=None):
        return runner.process_plan(self.store, self.run_id, {"candidates": candidates, "state_updates": updates or []}, self.config, apply, STAMP, create or self.create)

    def test_settings_are_shared_and_validated(self):
        self.store.save_settings({"daily_limit": 4, "model": "custom:model"})
        self.assertEqual(Store(self.store.path).settings()["daily_limit"], 4)
        for values in ({"unknown": 1}, {"daily_limit": True}, {"notify_start_hour": 22}, {"model": "x;run"}):
            with self.assertRaises(ValueError):
                self.store.save_settings(values)
        self.assertEqual(self.store.settings()["daily_limit"], 4)

    def test_legacy_import_once_preserves_dates(self):
        entry = {"item_id": "job:old", "guid": "old-guid", "due": "2026-10-27T10:00:00+08:00", "created_at": "2026-10-25T19:00:00+08:00"}
        (self.base / "sent.jsonl").write_text(json.dumps(entry), encoding="utf-8")
        self.store.import_legacy(self.base)
        self.store.import_legacy(self.base)
        rows = self.store.list_rows("reminders")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "legacy")
        self.assertEqual(rows[0]["resource_type"], "task")
        self.assertEqual(rows[0]["created_at"], entry["created_at"])
        self.store.enrich_legacy_titles("## tasks\n未完成的飞书任务：\n- 真实提醒内容 | guid=old-guid | due=2026-10-27 | 用户要求确认面试\n\n## calendar\n无日程")
        self.assertEqual(self.store.list_rows("reminders")[0]["title"], "真实提醒内容")
        self.assertEqual(self.store.list_rows("items")[0]["title"], "真实提醒内容")

    def test_repeated_run_does_not_create_duplicates(self):
        self.assertEqual(len(self.process([item()])["created"]), 1)
        self.assertEqual(len(self.process([item()])["created"]), 0)
        self.assertEqual(len(self.created), 1)

    def test_past_reminder_does_not_block_a_later_day(self):
        self.assertEqual(len(self.process([item("job:one", "2026-10-26T10:00:00+08:00")])["created"]), 1)
        # Deadline-free items are spaced at least 3 days apart (reminder_core.cadence).
        later = STAMP + dt.timedelta(days=3)
        result = runner.process_plan(
            self.store, self.run_id,
            {"candidates": [item("job:one", "2026-10-29T10:00:00+08:00")], "state_updates": []},
            self.config, True, later, self.create)
        self.assertEqual(len(result["created"]), 1)
        self.assertEqual(len(self.created), 2)
        self.assertEqual(len(self.store.list_rows("reminders")), 2)

    def test_daily_limit_persists_between_runs(self):
        self.process([item("job:a"), item("job:b")])
        result = self.process([item("job:c")])
        self.assertEqual(len(self.created), 2)
        self.assertIn("每日", result["skipped"][0]["reason"])
        self.assertEqual(len(self.store.list_rows("items")), 3)

    def test_per_run_limit_keeps_unselected_items(self):
        self.config["max_per_run"] = 1
        self.process([item("job:a"), item("job:b")])
        self.assertEqual(len(self.created), 1)
        self.assertEqual(len(self.store.list_rows("items")), 2)

    def test_dry_run_has_no_business_writes(self):
        self.process([item()], apply=False)
        self.assertEqual(self.created, [])
        self.assertEqual(self.store.list_rows("items"), [])
        self.assertEqual(self.store.list_rows("reminders"), [])

    def test_ambiguous_write_is_not_retried(self):
        def timeout(*args):
            raise TimeoutError("network timeout after write")
        self.process([item()], create=timeout)
        self.assertEqual(self.store.list_rows("reminders")[0]["status"], "uncertain")
        result = self.process([item()])
        self.assertFalse(result["created"])
        self.assertEqual(self.created, [])

    def test_invalid_times_are_not_scheduled_but_items_persist(self):
        for idx, when in enumerate(("2026-10-25T10:00:00+08:00", "2026-10-26T23:00:00+08:00", "2026-11-10T10:00:00+08:00", None)):
            self.process([item("job:"+str(idx), when)])
        self.assertFalse(self.created)
        self.assertEqual(len(self.store.list_rows("items")), 4)
        with self.assertRaises(ValueError):
            runner.validate_candidate(item(due="2026-10-26T10:00:00"), self.config, STAMP)

    def test_completion_is_not_overwritten_by_new_candidate(self):
        self.store.upsert_item(item(), self.run_id)
        self.process([], updates=[{"item_id": "job:one", "status": "completed", "evidence": "用户明确表示已完成", "observed_at": STAMP.isoformat()}])
        self.process([item()])
        self.assertFalse(self.created)
        self.assertEqual(self.store.list_rows("items")[0]["status"], "completed")

    def test_os_lock_releases_even_if_exception(self):
        with self.assertRaises(ValueError):
            with execution_lock(self.base):
                with self.assertRaises(RuntimeError):
                    with execution_lock(self.base):
                        pass
                raise ValueError()
        with execution_lock(self.base):
            pass

    def test_model_prose_rejected_structured_json_accepted(self):
        with self.assertRaises(ValueError):
            runner.decode_plan(json.dumps({"subtype": "success", "result": "说明一下：```json []```"}))
        plan, cost = runner.decode_plan(json.dumps({"subtype": "success", "structured_output": {"candidates": [], "state_updates": []}, "total_cost_usd": .1}))
        self.assertEqual(plan["candidates"], [])
        self.assertEqual(cost, .1)

    def test_message_timestamp_and_completion_are_preserved(self):
        messages = [
            {"timestamp": "2026-09-01T10:00:00+08:00", "type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "旧面试需要提醒"}]}},
            {"timestamp": "2026-10-25T20:00:00+08:00", "type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "已经完成了，不用去了"}]}},
            {"timestamp": "2026-10-25T20:01:00+08:00", "type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "记录已完成"}]}},
        ]
        (self.base / "session.jsonl").write_text("\n".join(json.dumps(m) for m in messages), encoding="utf-8")
        result = export_messages.export("codex", self.base, 48, 10000, True, STAMP)
        self.assertNotIn("旧面试", result)
        self.assertIn("已经完成", result)
        self.assertIn("记录已完成", result)

    def test_failed_sources_do_not_become_empty_data(self):
        failure = types.SimpleNamespace(stdout=json.dumps({"ok": False, "error": {"type": "authentication"}}), stderr="", returncode=1)
        with patch.object(feishu, "wsl", return_value=failure), patch.object(sys, "argv", ["feishu.py", "agenda"]):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                code = feishu.main()
            self.assertNotEqual(code, 0)
            self.assertNotIn("无日程", out.getvalue())
        with self.assertRaises(RuntimeError):
            feishu.compact_tasks(failure.stdout)

    def test_calendar_key_is_forwarded(self):
        response = types.SimpleNamespace(stdout=json.dumps({"ok": True, "data": {"event": {"event_id": "test_0", "reminders": [{"minutes": 0}]}}}), stderr="", returncode=0)
        args = ["feishu.py", "calendar", "--summary", "audit", "--description", "audit", "--due", "2026-10-26T10:00:00+08:00", "--key", "stable-key"]
        with patch.object(feishu, "wsl", return_value=response) as call, patch.object(sys, "argv", args), contextlib.redirect_stdout(io.StringIO()):
            feishu.main()
            self.assertIn("--idempotency-key stable-key", call.call_args.args[0])


class TestHTTP(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.server = Console(("127.0.0.1", 0), Path(self.temp.name) / "test.sqlite3", "test-password-123456")
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.cleanup_server)

    def cleanup_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.temp.cleanup()

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        conn.request(method, path, body, headers or {})
        result = conn.getresponse()
        data = result.read()
        code, hs = result.status, dict(result.getheaders())
        conn.close()
        return code, hs, data

    def test_authentication_and_settings_roundtrip(self):
        self.assertEqual(self.request("GET", "/api/state")[0], 401)
        self.assertEqual(self.request("GET", "/")[0], 303)
        self.assertEqual(self.request("POST", "/login", "password=wrong")[0], 401)
        code, headers, _ = self.request("POST", "/login", "password=test-password-123456")
        self.assertEqual(code, 303)
        self.assertIn("Max-Age=2592000", headers["Set-Cookie"])
        cookie = headers["Set-Cookie"].split(";", 1)[0]
        auth = {"Cookie": cookie, "X-Reminder-Token": self.server.token}
        code, _, data = self.request("POST", "/api/settings", json.dumps({"daily_limit": 5}), auth)
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(data)["settings"]["daily_limit"], 5)
        code, _, data = self.request("GET", "/api/state", headers={"Cookie": cookie})
        self.assertEqual(json.loads(data)["settings"]["daily_limit"], 5)
        bad = auth | {"Origin": "https://untrusted.example"}
        self.assertEqual(self.request("POST", "/api/settings", "{}", bad)[0], 403)
        self.assertEqual(self.request("GET", "/manager.key", headers={"Cookie": cookie})[0], 404)
        self.assertEqual(self.request("POST", "/api/settings", "{}", {"Cookie": cookie})[0], 403)
        self.assertEqual(self.request("GET", "/api/state", headers={"Host": "untrusted.example", "Cookie": cookie})[0], 403)

    def test_change_access_password_rotates_sessions(self):
        self.server.password_path = Path(self.temp.name) / 'remote-access.key'
        _, headers, _ = self.request('POST', '/login', 'password=test-password-123456')
        old_cookie = headers['Set-Cookie'].split(';', 1)[0]
        auth = {'Cookie': old_cookie, 'X-Reminder-Token': self.server.token}
        self.assertEqual(self.request('POST', '/api/access/password',
                                      json.dumps({'password': 'short'}), auth)[0], 400)
        code, headers, _ = self.request('POST', '/api/access/password',
                                        json.dumps({'password': 'new-password-123456'}), auth)
        self.assertEqual(code, 200)
        new_cookie = headers['Set-Cookie'].split(';', 1)[0]
        self.assertNotEqual(new_cookie, old_cookie)
        self.assertEqual((Path(self.temp.name) / 'remote-access.key').read_text(), 'new-password-123456')
        self.assertEqual(self.request('GET', '/api/state', headers={'Cookie': old_cookie})[0], 401)
        self.assertEqual(self.request('GET', '/api/state', headers={'Cookie': new_cookie})[0], 200)
        self.assertEqual(self.request('POST', '/login', 'password=test-password-123456')[0], 401)
        self.assertEqual(self.request('POST', '/login', 'password=new-password-123456')[0], 303)

    def test_login_session_survives_restart_until_password_changes(self):
        restarted = Console(("127.0.0.1", 0), Path(self.temp.name) / "restart.sqlite3", "test-password-123456")
        self.addCleanup(restarted.server_close)
        self.assertEqual(restarted.session, self.server.session)
        self.assertEqual(restarted.token, self.server.token)
        rotated = Console(("127.0.0.1", 0), Path(self.temp.name) / "rotated.sqlite3", "another-password-123456")
        self.addCleanup(rotated.server_close)
        self.assertNotEqual(rotated.session, self.server.session)
        self.assertNotEqual(rotated.token, self.server.token)

    def test_delayed_task_create_idempotency_state_and_cancel(self):
        _, headers, _ = self.request("POST", "/login", "password=test-password-123456")
        auth = {"Cookie": headers["Set-Cookie"].split(";", 1)[0], "X-Reminder-Token": self.server.token}
        body = {"title": "测试查询", "action": "query", "question": "是否有公告？",
                "sources": ["https://example.com/jobs"], "execute_at": "2099-01-01T10:00:00+08:00",
                "request_key": "http-test", "notify": False}
        code, _, data = self.request("POST", "/api/tasks/create", json.dumps(body), auth)
        self.assertEqual(code, 201)
        task = json.loads(data)["task"]
        self.assertEqual(task["status"], "pending")
        code, _, data = self.request("POST", "/api/tasks/create", json.dumps(body), auth)
        self.assertEqual(json.loads(data)["task"]["id"], task["id"])
        code, _, data = self.request("GET", "/api/state", headers=auth)
        self.assertEqual(len(json.loads(data)["work_tasks"]), 1)
        code, _, data = self.request("POST", "/api/tasks/cancel", json.dumps({"task_id": task["id"]}), auth)
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(data)["task"]["status"], "cancelled")
        self.assertFalse(self.server.repository.rows("work_notifications"))

    def test_local_access_and_remote_login_are_independent(self):
        self.server.allow_local = True
        self.assertEqual(self.request('GET', '/api/state')[0], 200)
        host = {'Host': 'example-tunnel.trycloudflare.com'}
        self.assertEqual(self.request('GET', '/api/state', headers=host)[0], 403)
        tunnel = {'status': 'running', 'url': 'https://example-tunnel.trycloudflare.com', 'error': '', 'pid': 12345}
        with patch.object(self.server.tunnel, 'snapshot', return_value=tunnel):
            self.assertEqual(self.request('GET', '/api/state', headers=host)[0], 401)
            code, headers, _ = self.request('POST', '/login', 'password=test-password-123456', host)
            self.assertEqual(code, 303)
            self.assertIn('Secure', headers['Set-Cookie'])
            auth = host | {'Cookie': headers['Set-Cookie'].split(';', 1)[0]}
            self.assertEqual(self.request('GET', '/api/state', headers=auth)[0], 200)
            self.assertEqual(self.request('GET', '/api/state', headers={'Host': 'another-tunnel.trycloudflare.com'})[0], 403)
            self.assertEqual(self.request('GET', '/api/state', headers={'CF-Connecting-IP': '1.1.1.1'})[0], 403)
        self.assertEqual(self.request('GET', '/api/state', headers=auth)[0], 403)
        self.assertEqual(self.request('GET', '/api/state')[0], 200)

    def test_named_domain_requires_login_even_with_forwarded_loopback_host(self):
        self.server.public_hosts = {'work.example.com'}
        self.server.allow_local = True
        remote = {'Host': 'work.example.com', 'CF-Connecting-IP': '203.0.113.10'}
        self.assertEqual(self.request('GET', '/api/state', headers=remote)[0], 401)
        code, headers, _ = self.request('POST', '/login', 'password=test-password-123456',
                                      remote | {'Origin': 'https://work.example.com'})
        self.assertEqual(code, 303)
        self.assertIn('Secure', headers['Set-Cookie'])
        auth = remote | {'Cookie': headers['Set-Cookie'].split(';', 1)[0]}
        self.assertEqual(self.request('GET', '/api/state', headers=auth)[0], 200)
        self.assertEqual(self.request('GET', '/api/fish/health', headers=auth)[0], 403)
        self.assertEqual(self.request('GET', '/api/state', headers={
            'Host': f'127.0.0.1:{self.server.server_port}', 'CF-Connecting-IP': '203.0.113.10',
            'Cookie': auth['Cookie']})[0], 403)

    def test_tunnel_controls_require_valid_auth_origin_and_token(self):
        with patch.object(self.server.tunnel, 'start', return_value={'status': 'starting', 'url': None}) as start:
            self.assertEqual(self.request('POST', '/api/tunnel/start', '{}')[0], 401)
            start.assert_not_called()
            self.server.allow_local = True
            self.assertEqual(self.request('POST', '/api/tunnel/start', '{}')[0], 403)
            auth = {'X-Reminder-Token': self.server.token}
            self.assertEqual(self.request('POST', '/api/tunnel/start', '{}', auth | {'Origin': 'https://untrusted.example'})[0], 403)
            start.assert_not_called()
            code, _, data = self.request('POST', '/api/tunnel/start', '{}', auth)
            self.assertEqual(code, 202)
            self.assertEqual(json.loads(data)['tunnel']['status'], 'starting')
            start.assert_called_once()
        with patch.object(self.server.tunnel, 'stop', return_value={'status': 'disabled', 'url': None}) as stop:
            code, _, data = self.request('POST', '/api/tunnel/stop', '{}', auth)
            self.assertEqual(code, 200)
            self.assertIsNone(json.loads(data)['tunnel']['url'])
            stop.assert_called_once()

    def test_tunnel_state_is_available_without_exposing_password(self):
        self.server.allow_local = True
        code, _, body = self.request('GET', '/api/state')
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body)['tunnel']['status'], 'disabled')
        self.assertNotIn(b'test-password-123456', body)

    def test_auto_continue_api_pins_model_and_keeps_session(self):
        self.server.allow_local = True
        body = {"title": "同会话推进", "prompt": "执行测试任务", "cwd": str(Path(self.temp.name).resolve())}
        payload = json.dumps(body)
        self.assertEqual(self.request('POST', '/api/auto/create', payload)[0], 403)
        auth = {"X-Reminder-Token": self.server.token}
        self.assertEqual(self.request('POST', '/api/auto/create', payload, auth | {'Origin': 'https://untrusted.example'})[0], 403)
        code, _, data = self.request('POST', '/api/auto/create', payload, auth)
        self.assertEqual(code, 201)
        task = json.loads(data)['task']
        self.assertEqual(task['model'], 'cn:deepseek-v4.1-flash')
        self.assertEqual(task['status'], 'paused')
        with patch.dict('os.environ', {'REMINDER_ALLOW_LINUX_RUN': '1'}), patch('app.routes.kick_auto') as kick:
            code, _, data = self.request('POST', '/api/auto/start', json.dumps({'task_id': task['id']}), auth)
            self.assertEqual(code, 200)
            self.assertEqual(json.loads(data)['task']['session_id'], task['session_id'])
            kick.assert_called_once()
        code, _, data = self.request('POST', '/api/auto/stop', json.dumps({'task_id': task['id']}), auth)
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(data)['task']['status'], 'paused')
        with patch.dict('os.environ', {'REMINDER_ALLOW_LINUX_RUN': '1'}), patch('app.routes.kick_auto'):
            code, _, data = self.request('POST', '/api/auto/start', json.dumps({'task_id': task['id'], 'rounds': 7}), auth)
            self.assertEqual(code, 200)
            self.assertEqual(json.loads(data)['task']['max_rounds'], 7)
            self.assertEqual(json.loads(data)['task']['session_id'], task['session_id'])
            self.assertEqual(self.request('POST', '/api/auto/start', json.dumps({'task_id': task['id'], 'rounds': 0}), auth)[0], 400)
            self.request('POST', '/api/auto/stop', json.dumps({'task_id': task['id']}), auth)
        data = json.loads(self.request('GET', '/api/state')[2])
        self.assertEqual(data['auto']['tasks'][0]['session_id'], task['session_id'])
        self.assertEqual(self.request('POST', '/api/auto/create', json.dumps(body | {'model': 'other'}), auth)[0], 400)
        self.assertEqual(self.request('POST', '/api/auto/create', json.dumps(body | {'prompt': '论文目标' * 2000}), auth)[0], 201)


if __name__ == "__main__":
    unittest.main()
