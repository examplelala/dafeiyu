"""Run `python serve.py` to open the local reminder console. No pip needed."""
from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import sys
import threading
import urllib.parse
import webbrowser

from store import BASE, Store
from reminder_core.repository import TaskRepository
from reminder_core.task_service import TaskService
from runtime import kick_worker, kick_progress_sync
from progress import record_progress
from store import execution_lock
from reminder_core.views import item_views, task_views, execution_view
from reminder_core import capabilities as caps
from reminder_core.manual_trigger import trigger_definition, TriggerConflict
from reminder_core.fish_link import fish_request, create_service
from reminder_core.tunnel import TunnelManager
from reminder_core.autocontinue import AutoContinue, kick_auto, kick_running
from reminder_core.model_fallback import ModelFallback
from reminder_core.dashboard import execution_metrics


LOGIN_PAGE = """<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>登录 · 大肥鱼</title><link rel="stylesheet" href="/style.css"><link rel="stylesheet" href="/theme.css"><body><main class="login-page"><form method="post" action="/login" class="panel login-form"><div class="brand-icon">◒</div><h1>大肥鱼</h1><p>输入本机生成的访问口令，查看你的提醒与事项。</p><label>访问口令<input type="password" name="password" required autocomplete="current-password" autofocus></label><button class="button primary full">进入管理页</button><p class="hint">{{ERROR}}</p></form></main></body></html>"""


class Console(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, db=None, remote_password=None, allow_local=False):
        super().__init__(address, Handler)
        self.store = Store(db)
        self.store.import_legacy(BASE)
        self.repository = TaskRepository(self.store)
        self.task_service = TaskService(self.repository)
        self.auto = AutoContinue(self.store)
        self.token = secrets.token_urlsafe(32)
        self.remote_password = remote_password
        self.allow_local = allow_local
        self.session = secrets.token_urlsafe(32)
        self.runtime = None
        self.runtime_lock = threading.Lock()
        self.tunnel = TunnelManager(self.server_port, BASE, self.tunnel_changed)
        self.worker = None
        self.worker_lock = threading.Lock()
        self._fish = None
        self._fish_lock = threading.Lock()

    def fish_service(self):
        with self._fish_lock:
            if self._fish is None:
                self._fish = create_service()
            return self._fish

    def tunnel_changed(self, state):
        with self.runtime_lock:
            if self.runtime is not None:
                self.runtime.update(tunnel_url=state['url'], cloudflared_pid=state['pid'], tunnel_status=state['status'])
                (BASE / 'console-runtime.json').write_text(json.dumps(self.runtime, ensure_ascii=False), encoding='utf-8')

    def server_close(self):
        if self._fish is not None:
            self._fish.close()
        self.tunnel.stop()
        super().server_close()


def capability_context(server):
    return caps.Context(server.task_service, server.repository, server.store)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        sys.stderr.write(f"{self.log_date_time_string()} {self.command} {urllib.parse.urlparse(self.path).path}\n")

    def reply(self, code, payload, content_type="application/json; charset=utf-8"):
        body = json.dumps(payload, ensure_ascii=False).encode() if isinstance(payload, (dict, list)) else payload
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(body)

    def valid_host(self):
        host = self.headers.get("Host", "")
        tunnel = self.server.tunnel.snapshot()
        remote = bool(self.server.remote_password and tunnel['status'] == 'running'
                      and host == urllib.parse.urlsplit(tunnel['url'] or '').netloc)
        return self.local_request() or remote

    def local_request(self):
        host = self.headers.get('Host', '')
        return (host in (f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}')
                and not any(self.headers.get(h) for h in ('CF-Connecting-IP', 'X-Forwarded-For', 'Forwarded')))

    def authenticated(self):
        if self.server.allow_local and self.local_request():
            return True
        if not self.server.remote_password:
            return self.local_request()
        from http.cookies import SimpleCookie
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
            value = cookie["reminder_session"].value if "reminder_session" in cookie else ""
        except Exception:
            return False
        return secrets.compare_digest(value, self.server.session)

    def redirect(self, location, session=False):
        self.send_response(303)
        self.send_header("Location", location)
        self.send_header("Cache-Control", "no-store")
        if session:
            secure = "; Secure" if self.headers.get("Host", "").endswith(".trycloudflare.com") else ""
            self.send_header("Set-Cookie", "reminder_session=" + self.server.session + "; HttpOnly; SameSite=Strict; Path=/" + secure)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def origin_allowed(self):
        origin = self.headers.get("Origin")
        host = self.headers.get("Host", "")
        expected = "https://" + host if host.endswith(".trycloudflare.com") else "http://" + host
        return not origin or origin == expected

    def do_GET(self):
        if not self.valid_host():
            return self.reply(403, {"error": "仅支持本机访问"})
        path = urllib.parse.urlparse(self.path).path
        if path == '/api/fish/health':
            if not self.local_request():
                return self.reply(403, {'error':'仅允许本机访问'})
            try:return self.reply(200, self.server.fish_service().health())
            except Exception:return self.reply(503, {'error':'小鱼适配模块暂时不可用'})
        if not self.authenticated() and path not in ("/login", "/style.css", "/theme.css"):
            if path.startswith("/api/"):
                return self.reply(401, {"error": "请先输入访问口令登录"})
            return self.redirect("/login")
        try:
            if path == "/login":
                if self.authenticated():
                    return self.redirect("/")
                return self.reply(200, LOGIN_PAGE.replace("{{ERROR}}", "").encode(), "text/html; charset=utf-8")
            if path in ('/api/fish/state','/api/fish/history'):
                try:return self.reply(200, fish_request(path.rsplit('/',1)[-1], service=self.server.fish_service()))
                except RuntimeError as exc:return self.reply(503, {'error':str(exc)})
            if path == "/api/state":
                store = self.server.store
                return self.reply(200, {
                    "settings": store.settings(), "summary": store.summary(),
                    "items": item_views(store), "reminders": store.list_rows("reminders", 300),
                    "runs": store.list_rows("runs", 200),
                    "busy": bool(self.server.worker and self.server.worker.poll() is None),
                    "database": str(store.path), "schedule": "Windows 计划任务 · 每天 03:00",
                    "tunnel_url": self.server.tunnel.snapshot()['url'],
                    "tunnel": self.server.tunnel.snapshot(),
                    "progress_events": store.list_rows("progress_events", 100),
                    "sync_jobs": store.list_rows("reminder_jobs", 100),
                    "work_tasks": self.server.repository.rows("work_tasks"),
                    "work_runs": self.server.repository.rows("work_runs"),
                    "notifications": self.server.repository.rows("work_notifications"),
                    "task_schedules": self.server.repository.rows("task_schedules"),
                    "task_counts": self.server.repository.counts(),
                    "auto": self.server.auto.snapshot(),
                    "dashboard": execution_metrics(store),
                    "task_view": task_views(store),
                    "model_policy": ModelFallback(store).snapshot(store.settings()),
                })
            if path.startswith('/api/executions/'):
                row = execution_view(self.server.store, urllib.parse.unquote(path.rsplit('/',1)[-1]))
                return self.reply(200 if row else 404, row or {'error':'执行记录不存在'})
            if path.startswith('/api/definitions/'):
                key = urllib.parse.unquote(path.rsplit('/',1)[-1])
                views = task_views(self.server.store, limit=None)
                definition = next((d for d in views['definitions'] if d['id']==key), None)
                if definition is None:
                    return self.reply(404, {'error':'任务不存在'})
                history = [r for r in views['executions'] if r.get('definition_id')==key]
                return self.reply(200, {'task':definition,'executions':history[:100],'total':len(history)})
            if path.startswith("/api/runs/"):
                row = self.server.store.run_detail(path.rsplit("/", 1)[-1])
                return self.reply(200 if row else 404, row or {"error": "运行记录不存在"})
            files = {"/": ("index.html", "text/html; charset=utf-8"),
                     "/app.js": ("app.js", "application/javascript; charset=utf-8"),
                     "/time-view.js": ("time-view.js", "application/javascript; charset=utf-8"),
                     "/style.css": ("style.css", "text/css; charset=utf-8"),
                     "/theme.css": ("theme.css", "text/css; charset=utf-8"),
                     "/dashboard.css": ("dashboard.css", "text/css; charset=utf-8"),
                     "/brand.svg": ("brand.svg", "image/svg+xml"),
                     "/brand.png": ("brand.png", "image/png"),
                     "/fish": ("index.html", "text/html; charset=utf-8"),
                     "/fish-markdown.js": ("fish-markdown.js", "application/javascript; charset=utf-8"),
                     "/fish.js": ("fish.js", "application/javascript; charset=utf-8"),
                     "/fish.css": ("fish.css", "text/css; charset=utf-8"),
                     "/fish-entry.js": ("fish-entry.js", "application/javascript; charset=utf-8")}
            if path not in files:
                return self.reply(404, {"error": "页面不存在"})
            name, content_type = files[path]
            body = (BASE / "static" / name).read_bytes() if content_type == "image/png" else (BASE / "static" / name).read_text(encoding="utf-8")
            if name in ("index.html","fish.html"):
                body = body.replace("{{TOKEN}}", self.server.token).replace("{{HEADER}}", "X-Reminder-Token")
            return self.reply(200, body if isinstance(body, bytes) else body.encode(), content_type)
        except Exception as exc:
            self.reply(500, {"error": str(exc)})

    def do_POST(self):
        if not self.valid_host() or not self.origin_allowed():
            return self.reply(403, {"error": "请求来源不允许"})
        if self.path in ('/fish-model/v1/messages', '/fish-model/messages', '/api/fish/connect'):
            return self.fish_internal()
        if self.path == "/login":
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 1024:
                    raise ValueError()
                value = urllib.parse.parse_qs(self.rfile.read(size).decode()).get("password", [""])[0]
                if self.server.remote_password and secrets.compare_digest(value, self.server.remote_password):
                    return self.redirect("/", session=True)
            except (ValueError, UnicodeError):
                pass
            return self.reply(401, LOGIN_PAGE.replace("{{ERROR}}", "口令不正确，请重新输入。").encode(), "text/html; charset=utf-8")
        if not self.authenticated():
            return self.reply(401, {"error": "请先登录"})
        if not secrets.compare_digest(self.headers.get("X-Reminder-Token", ""), self.server.token):
            return self.reply(403, {"error": "请从本机管理页操作"})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            max_size = 262144 if self.path == "/api/auto/create" else 65536 if self.path == "/api/fish/memory" else 16384
            if not 0 <= size <= max_size:
                return self.reply(413, {"error": "请求过大"})
            body = json.loads(self.rfile.read(size) or b"{}")
            if not isinstance(body, dict):
                raise ValueError("请求必须为 JSON 对象")
            if self.path in ('/api/tunnel/start', '/api/tunnel/stop'):
                if body:
                    raise ValueError('此操作不需要额外参数')
                if self.path.endswith('/start'):
                    if not self.server.remote_password:
                        raise ValueError('请先配置访问口令，再开启公网访问')
                    return self.reply(202, {'tunnel': self.server.tunnel.start()})
                return self.reply(200, {'tunnel': self.server.tunnel.stop()})
            if self.path.startswith('/api/fish/'):
                action=self.path.rsplit('/',1)[-1]
                if action not in ('chat','memory','quiet','hide','show','exit'):raise ValueError('不支持的小鱼操作')
                try:return self.reply(200, fish_request(action,body, service=self.server.fish_service()))
                except RuntimeError as exc:return self.reply(503, {'error':str(exc)})
            if self.path == '/api/schedule':
                if set(body) - {'id', 'times'} or not isinstance(body.get('id'), str):
                    raise ValueError('请提供定时任务和检查时刻')
                return self.reply(200, {'schedule': self.server.repository.update_schedule_times(body['id'], body['times'])})
            if self.path == "/api/settings":
                return self.reply(200, {"settings": self.server.store.save_settings(body)})
            if self.path == '/api/items/progress':
                if set(body) != {'item_id','action','request_key','observed_at'} or not isinstance(body['item_id'],str) or body['action'] not in ('complete','reopen'):
                    raise ValueError('请提供事项、complete/reopen、request_key 和 observed_at')
                if not isinstance(body['request_key'],str) or not body['request_key'] or not isinstance(body['observed_at'],str) or not body['observed_at']:
                    raise ValueError('操作标识和时间不能为空')
                store = self.server.store
                try:
                    with execution_lock(store.path.parent):
                        result = record_progress(store, {**body,
                            'evidence':'用户在工作台标记完成' if body['action']=='complete' else '用户在工作台恢复跟进',
                            'source':'web-workbench'}, apply=True, origin='web')
                except RuntimeError as exc:
                    if str(exc) == '已有一轮检查正在执行':
                        return self.reply(409, {'error':'后台正在更新事项，请稍后重试。'})
                    raise
                sync_pid = None
                try:
                    sync_pid = kick_progress_sync(store)
                except OSError:
                    pass  # Durable pending jobs are retried by the minute dispatcher.
                item = next(x for x in item_views(store) if x['item_id']==body['item_id'])
                return self.reply(200, {'progress':result,'item':item,'sync_pending':item['reminder_sync_pending'],'sync_pid':sync_pid})
            if self.path == "/api/auto/create":
                task = self.server.auto.create(body)
                return self.reply(201, {"task": task})
            if self.path in ("/api/auto/start", "/api/auto/stop"):
                valid_keys = {"task_id", "rounds"} if self.path.endswith("/start") else {"task_id"}
                if "task_id" not in body or not set(body) <= valid_keys or not isinstance(body["task_id"], str):
                    raise ValueError("请提供 task_id")
                task_id = body["task_id"]
                if self.path.endswith("/start"):
                    if os.name != "nt" and not os.environ.get("REMINDER_ALLOW_LINUX_RUN"):
                        raise ValueError("请从 Windows 工作台启动，以使用本机 Claude 模型网关")
                    task = self.server.auto.start(task_id, body.get("rounds"))
                    kick_auto(self.server.auto, task_id)
                else:
                    task = self.server.auto.stop(task_id)
                return self.reply(200, {"task": task})
            if self.path == '/api/definitions/trigger':
                if set(body) != {'definition_id', 'request_key', 'preview'}:
                    raise ValueError('请提供任务标识、操作标识和预览方式')
                if os.name != 'nt' and not os.environ.get('REMINDER_ALLOW_LINUX_RUN'):
                    return self.reply(400, {'error':'请从 Windows 工作台启动执行'})
                task = trigger_definition(self.server.repository, **body)
                pid = kick_worker(self.server.repository) if task['status']=='ready' else None
                return self.reply(202, {'task':task, 'worker_pid':pid})
            if self.path == "/api/tasks/create":
                task = caps.execute("task.schedule", body, capability_context(self.server))
                if task["status"] == "ready" and os.name == "nt":
                    kick_worker(self.server.repository)
                return self.reply(201, {"task": task})
            if self.path == "/api/tasks/cancel":
                if set(body) != {"task_id"} or not isinstance(body["task_id"], str):
                    raise ValueError("请提供 task_id")
                return self.reply(200, {"task": caps.execute("task.cancel", body, capability_context(self.server))})
            if self.path == "/api/run":
                if set(body) != {"apply"} or type(body["apply"]) is not bool:
                    raise ValueError("apply 必须为布尔值")
                if os.name != "nt" and not os.environ.get("REMINDER_ALLOW_LINUX_RUN"):
                    return self.reply(400, {"error": "自动执行依赖 Windows 模型网关，请在 Windows 中启动管理页；当前仍可查看数据和保存配置"})
                with self.server.worker_lock:
                    if self.server.worker and self.server.worker.poll() is None:
                        return self.reply(409, {"error": "已有检查正在运行"})
                    task = self.server.task_service.create({"title": "手动开放事项检查", "action": "scan", "apply": body["apply"], "notify": False}, origin="web", internal=True)
                    pid = kick_worker(self.server.repository)
                return self.reply(202, {"started": True, "task_id": task["id"], "worker_pid": pid, "mode": "APPLY" if body["apply"] else "DRY_RUN"})
            return self.reply(404, {"error": "接口不存在"})
        except caps.ConfirmationRequired as exc:
            self.reply(409, {"error": str(exc), "capability": exc.capability,
                             "confirm_required": True})
        except TriggerConflict as exc:
            self.reply(409, {"error": str(exc)})
        except (ValueError, TypeError) as exc:
            self.reply(400, {"error": str(exc)})
        except Exception as exc:
            self.reply(500, {"error": str(exc)})

    def fish_internal(self):
        # Native pet uses a durable capability token, never the browser session/token.
        if not self.local_request():
            return self.reply(403, {'error':'仅允许本机访问'})
        try:
            service=self.server.fish_service()
            supplied=self.headers.get('X-Fish-Token') or self.headers.get('x-api-key') or self.headers.get('Authorization','').removeprefix('Bearer ')
            if not service.authorized(supplied):
                return self.reply(403, {'error':'小鱼访问令牌无效'})
            size=int(self.headers.get('Content-Length','0'))
            limit=1024 if self.path=='/api/fish/connect' else 262144
            if not 0<size<=limit:
                return self.reply(413, {'error':'请求过大或为空'})
            body=json.loads(self.rfile.read(size))
            if not isinstance(body,dict):raise ValueError('请求必须为 JSON 对象')
            if self.path=='/api/fish/connect':
                if body:raise ValueError('此操作不需要参数')
                service.activate()
                return self.reply(200, service.health())
            code,payload,kind=service.model_reply(body)
            return self.reply(code,payload,kind)
        except ValueError as exc:
            return self.reply(400, {'error':str(exc)})
        except Exception:
            return self.reply(503, {'error':'小鱼适配模块暂时不可用'})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--db", help="可选的 SQLite 路径，默认使用脚本目录中的 reminder.sqlite3")
    parser.add_argument("--tunnel", action="store_true", help="启动受口令保护的 Cloudflare 临时隧道")
    args = parser.parse_args()
    path = BASE / "remote-access.key"
    if not path.exists():
        path.write_text(secrets.token_urlsafe(14), encoding="utf-8")
        try:
            path.chmod(0o600)
        except OSError:
            pass
    password = path.read_text(encoding="utf-8").strip()
    if len(password) < 6:
        raise ValueError("remote-access.key 口令至少需要 6 个字符")
    server = Console(("127.0.0.1", args.port), args.db, password, allow_local=True)
    try:
        server.fish_service().resume_if_running()
    except Exception:
        print('小鱼适配模块尚未就绪；工作台继续运行。', flush=True)
    kick_running(server.store)
    url = f"http://127.0.0.1:{server.server_port}"
    print(f"大肥鱼：{url}\n数据库：{server.store.path}\n按 Ctrl+C 关闭管理页服务；Windows 定时任务独立运行。", flush=True)
    server.runtime = {"pid": os.getpid(), "local_url": url, "started_at": __import__("store").now()}
    server.tunnel_changed(server.tunnel.snapshot())
    if args.tunnel:
        server.tunnel.start()
    else:
        print("默认仅本机访问；需要远程连接时，在管理页开启公网访问。", flush=True)
    if not args.no_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
