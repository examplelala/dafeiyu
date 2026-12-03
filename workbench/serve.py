"""Run `python serve.py` to open the local reminder console. No pip needed."""
from __future__ import annotations

import argparse
import gzip
import hashlib
import hmac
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
from app import routes
from app.agent_events import AgentEvents
from app.file_browser import FileBrowser
from app.manager_credits import ManagerCredits
from reminder_core import capabilities as caps
from reminder_core.repository import TaskRepository
from reminder_core.task_service import TaskService
from reminder_core.manual_trigger import TriggerConflict
from reminder_core.fish_link import create_service
from reminder_core.tunnel import TunnelManager
from reminder_core.public_access import PublicAccess
from reminder_core.autocontinue import AutoContinue, kick_running
from reminder_core.execution.service import ExecutionService
from app.application import Application
from core.infrastructure.pump import MessagePump


from app.pages import LOGIN_PAGE, login_page, local_window_destination, login_destination


def session_token(password):
    """Stable session token derived from the access password (survives restarts)."""
    return hmac.new(password.encode(), b'reminder-session-v1', hashlib.sha256).hexdigest()


class Console(ThreadingHTTPServer):
    daemon_threads = True
    # Windows Python 3.10 defaults to five pending connections. A cold page load
    # through the HTTP/2 tunnel opens many origin connections at once; queue the
    # burst instead of refusing assets and leaving navigation uninitialized.
    request_queue_size = 128

    def __init__(self, address, db=None, remote_password=None, allow_local=False):
        super().__init__(address, Handler)
        self.store = Store(db)
        self.store.import_legacy(self.store.path.parent)
        self.repository = TaskRepository(self.store)
        self.task_service = TaskService(self.repository)
        self.auto = AutoContinue(self.store)
        self.executions = ExecutionService(self.store)
        self.files = FileBrowser(self.store.path.parent)
        self.manager_credits = ManagerCredits(self.store.path.parent)
        self.application = Application(self.store, self.repository, self.task_service, self.auto, self.executions,
            launch_work=lambda repo: routes.kick_worker(repo),
            launch_auto=lambda manager, identity: routes.kick_auto(manager, identity),
            launch_sync=lambda store: routes.kick_progress_sync(store),
            can_execute=lambda: os.name == 'nt' or bool(os.environ.get('REMINDER_ALLOW_LINUX_RUN')))
        # The page capability follows the same password lifetime as the login.
        # Keeping it stable avoids rejecting an open page after a service restart.
        self.token = (hmac.new(remote_password.encode(), b'reminder-page-v1', hashlib.sha256).hexdigest()
                      if remote_password else secrets.token_urlsafe(32))
        self.remote_password = remote_password
        self.allow_local = allow_local
        self.public_access = PublicAccess(self.store.path.parent)
        self.public_hosts = self.public_access.hosts | {h.strip().lower() for h in os.environ.get('REMINDER_PUBLIC_HOSTS', '').split(',') if h.strip()}
        # 会话令牌由口令派生：服务重启后浏览器仍保持登录，改口令即全部失效。
        self.password_path = BASE / 'remote-access.key'
        self.password_lock = threading.Lock()
        self.session = session_token(remote_password) if remote_password else secrets.token_urlsafe(32)
        self.runtime = None
        self.runtime_lock = threading.Lock()
        self.tunnel = TunnelManager(self.server_port, BASE, self.tunnel_changed)
        self.worker = None
        self.worker_lock = threading.Lock()
        self._fish = None
        self._fish_lock = threading.Lock()
        self.message_pump = None
        self._agent_events = None
        self._agent_events_lock = threading.Lock()
        self._local_windows = None
        self._local_windows_lock = threading.Lock()

    def set_password(self, password):
        with self.password_lock:
            temporary = self.password_path.with_name(self.password_path.name + '.tmp')
            temporary.write_text(password, encoding='utf-8')
            try:
                temporary.chmod(0o600)
            except OSError:
                pass
            os.replace(temporary, self.password_path)
            self.remote_password = password
            self.session = session_token(password)
            self.token = hmac.new(password.encode(), b'reminder-page-v1', hashlib.sha256).hexdigest()

    def start_dispatch(self):
        if self.message_pump is None:
            self.message_pump = MessagePump(self.application.flush_notifications)
            self.message_pump.start()

    def fish_service(self):
        with self._fish_lock:
            if self._fish is None:
                self._fish = create_service()
                from app.notification_replies import NotificationReplies
                self._fish.bind_application(self.application, NotificationReplies(self.application, self.local_windows))
            return self._fish

    def agent_events(self):
        with self._agent_events_lock:
            if self._agent_events is None:
                root = self.store.path.parent / 'worker-state'
                self._agent_events = AgentEvents(root / 'agent-events', root / 'agent-events.sqlite3').start()
            return self._agent_events

    def local_windows(self):
        with self._local_windows_lock:
            if self._local_windows is None:
                from app.local_windows import LocalWindows
                self._local_windows = LocalWindows(self.store)
            return self._local_windows

    def tunnel_changed(self, state):
        with self.runtime_lock:
            if self.runtime is not None:
                self.runtime.update(tunnel_url=state['url'], cloudflared_pid=state['pid'], tunnel_status=state['status'])
                (BASE / 'console-runtime.json').write_text(json.dumps(self.runtime, ensure_ascii=False), encoding='utf-8')

    def server_close(self):
        if self._local_windows is not None:
            self._local_windows.close()
        self.manager_credits.close()
        self.files.close()
        if self._agent_events is not None:
            self._agent_events.close()
        self.public_access.close()
        self.application.close()
        if self.message_pump is not None:
            self.message_pump.close()
        if self._fish is not None:
            self._fish.close()
        self.tunnel.stop()
        super().server_close()


def capability_context(server):
    return caps.Context(server.task_service, server.repository, server.store)


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    timeout = 15

    def log_message(self, fmt, *args):
        sys.stderr.write(f"{self.log_date_time_string()} {self.command} {urllib.parse.urlparse(self.path).path}\n")

    def reply(self, code, payload, content_type="application/json; charset=utf-8", headers=None):
        body = json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode() if isinstance(payload, (dict, list)) else payload
        headers = {'Cache-Control': 'no-store', 'Content-Security-Policy':
                   "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' blob:; "
                   "frame-src 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'", **(headers or {})}
        if code >= 400:
            # Rejected requests may still have an unread POST body.
            self.close_connection = True
            headers['Connection'] = 'close'
        compressible = content_type.split(';', 1)[0] in (
            'application/json', 'application/javascript', 'text/html', 'text/css', 'image/svg+xml')
        if compressible:
            headers['Vary'] = 'Accept-Encoding'
            encodings = {}
            for value in self.headers.get('Accept-Encoding', '').split(','):
                parts = value.strip().lower().split(';')
                weight = 1.0
                for part in parts[1:]:
                    if part.strip().startswith('q='):
                        try: weight = float(part.strip()[2:])
                        except ValueError: weight = 0
                encodings[parts[0]] = weight
            if code == 200 and len(body) >= 1024 and encodings.get('gzip', encodings.get('*', 0)) > 0:
                compressed = gzip.compress(body, compresslevel=5, mtime=0)
                if len(compressed) < len(body):
                    body = compressed
                    headers['Content-Encoding'] = 'gzip'
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        if code != 304:
            self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        for key, value in headers.items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)

    def valid_host(self):
        host = self.headers.get("Host", "")
        hostname = host.split(':')[0].lower()
        tunnel = self.server.tunnel.snapshot()
        remote = bool(self.server.remote_password and tunnel['status'] == 'running'
                      and host == urllib.parse.urlsplit(tunnel['url'] or '').netloc)
        named = bool(self.server.remote_password and hostname in self.server.public_hosts)
        return self.local_request() or remote or named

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

    def session_cookie(self):
        hostname = self.headers.get("Host", "").split(':')[0].lower()
        secure = "; Secure" if hostname.endswith(".trycloudflare.com") or hostname in self.server.public_hosts else ""
        return ("reminder_session=" + self.server.session
                + "; Max-Age=2592000; HttpOnly; SameSite=Strict; Path=/" + secure)

    def redirect(self, location, session=False):
        self.send_response(303)
        self.send_header("Location", location)
        self.send_header("Cache-Control", "no-store")
        if session:
            self.send_header("Set-Cookie", self.session_cookie())
        self.send_header("Content-Length", "0")
        self.end_headers()

    def origin_allowed(self):
        origin = self.headers.get("Origin")
        host = self.headers.get("Host", "")
        hostname = host.split(':')[0].lower()
        secure = hostname.endswith(".trycloudflare.com") or hostname in self.server.public_hosts
        expected = ("https://" if secure else "http://") + host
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
            query=urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            if path == '/location-update':
                device = query.get('device', ['auto'])[0]
                if device in ('phone', 'computer', 'auto'):
                    return self.redirect('/login?location=' + device)
            identity=query.get('window',[''])[0]
            if query.get('view') in (['local-windows'], ['daxiaojie'], ['hakimi']) and local_window_destination(identity)!='/':
                return self.redirect('/login?window='+identity)
            return self.redirect("/login")
        try:
            return routes.get(self, path)
        except ValueError as exc:
            self.reply(400, {"error": str(exc)})
        except Exception as exc:
            self.reply(500, {"error": str(exc)})

    def do_HEAD(self):
        if not self.valid_host():
            return self.reply(403, {'error': '请求来源不允许'})
        if not self.authenticated():
            return self.reply(401, {'error': '请先登录'})
        path = urllib.parse.urlsplit(self.path).path
        if path not in ('/api/files/download', '/api/files/content', '/api/files/slides/content'):
            return self.reply(405, {'error': '此接口不支持 HEAD'}, headers={'Allow': 'GET, POST'})
        from app.file_routes import handle
        return handle(self, path, head=True)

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
                fields = urllib.parse.parse_qs(self.rfile.read(size).decode())
                value = fields.get("password", [""])[0]
                if self.server.remote_password and secrets.compare_digest(value, self.server.remote_password):
                    return self.redirect(login_destination(fields.get("window", [""])[0], fields.get('location', [''])[0]), session=True)
            except (ValueError, UnicodeError):
                pass
            return self.reply(401, login_page("口令不正确，请重新输入。", locals().get("fields", {}).get("window", [""])[0], locals().get('fields', {}).get('location', [''])[0]).encode(), "text/html; charset=utf-8")
        if not self.authenticated():
            return self.reply(401, {"error": "请先登录"})
        if not secrets.compare_digest(self.headers.get("X-Reminder-Token", ""), self.server.token):
            return self.reply(403, {"error": "页面操作凭证已过期，请刷新网页后重试", "code": "page_token_expired"})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            max_size = (524288 if self.path == "/api/inspection/import" else 262144 if self.path in ("/api/auto/create", "/api/research/create") else 65536 if self.path in ("/api/fish/memory", "/api/assistant/tools/invoke")
                        # Up to 4 images (10 MB each, base64 encoded) for 白龙 / 大小姐.
                        else 56 * 1024 * 1024 if (re.fullmatch(r"/api/agents/[a-z]+/send", self.path) or re.fullmatch(r"/api/local-windows/[a-f0-9]{32}/send", self.path) or re.fullmatch(r"/api/agents/hakimi/windows/[a-f0-9]{32}/send", self.path)) else 16384)
            if not 0 <= size <= max_size:
                return self.reply(413, {"error": "请求过大"})
            body = json.loads(self.rfile.read(size) or b"{}")
            if not isinstance(body, dict):
                raise ValueError("请求必须为 JSON 对象")
            return routes.post(self, urllib.parse.urlparse(self.path).path, body)
        except caps.ConfirmationRequired as exc:
            self.reply(409, {"error": str(exc), "capability": exc.capability,
                             "confirm_required": True})
        except TriggerConflict as exc:
            self.reply(409, {"error": str(exc)})
        except (ValueError, TypeError) as exc:
            self.reply(400, {"error": str(exc)})
        except Exception as exc:
            self.reply(500, {"error": str(exc)})

    def do_PATCH(self):
        if not self.path.startswith(('/api/local-windows/', '/api/agents/hakimi/windows/')):
            return self.reply(405, {'error': '不支持此操作'})
        return self.do_POST()

    def do_DELETE(self):
        if not self.path.startswith(('/api/local-windows/', '/api/agents/hakimi/windows/')):
            return self.reply(405, {'error': '不支持此操作'})
        return self.do_POST()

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
    if os.name != 'nt' and (not args.db or Path(args.db).resolve() == BASE / 'reminder.sqlite3'):
        parser.error('正式工作台只在 Windows 运行。WSL 开发验证请用 --db 指向独立测试数据库，避免重复启动正式服务。')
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
    server.start_dispatch()
    kick_running(server.store)
    url = f"http://127.0.0.1:{server.server_port}"
    print(f"大肥鱼：{url}\n数据库：{server.store.path}\n按 Ctrl+C 关闭管理页服务；Windows 定时任务独立运行。", flush=True)
    server.runtime = {"pid": os.getpid(), "local_url": url, "started_at": __import__("store").now()}
    server.tunnel_changed(server.tunnel.snapshot())
    if args.tunnel:
        server.tunnel.start()
    elif server.public_access.tunnel_id:
        print('固定域名已配置：' + ', '.join(sorted(server.public_hosts)), flush=True)
    else:
        print("默认仅本机访问；需要远程连接时，在管理页开启公网访问。", flush=True)
    if not args.no_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        server.public_access.start()
        if server.public_access.process is not None:
            server.runtime.update(public_hosts=sorted(server.public_hosts),
                                  named_tunnel_pid=server.public_access.process.pid)
            server.tunnel_changed(server.tunnel.snapshot())
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
