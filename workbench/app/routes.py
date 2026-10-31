"""HTTP routes. Auth, sockets and framing belong to serve.py, not here."""
import urllib.parse
from core.contracts import InvocationContext

from store import BASE
from runtime import kick_worker, kick_progress_sync
from reminder_core.views import item_views, task_views, execution_view
from reminder_core.fish_link import fish_request
from reminder_core.autocontinue import kick_auto
from reminder_core.model_fallback import ModelFallback
from reminder_core.dashboard import execution_metrics
from reminder_core.timeline import build as build_timeline
from reminder_core import capabilities as caps
from .pages import LOGIN_PAGE


def capability_context(server):
    return caps.Context(server.task_service, server.repository, server.store)


def get(handler, path):
    if path == "/login":
        if handler.authenticated():
            return handler.redirect("/")
        return handler.reply(200, LOGIN_PAGE.replace("{{ERROR}}", "").encode(), "text/html; charset=utf-8")
    if path in ('/api/fish/state','/api/fish/history'):
        try:return handler.reply(200, fish_request(path.rsplit('/',1)[-1], service=handler.server.fish_service()))
        except RuntimeError as exc:return handler.reply(503, {'error':str(exc)})
    if path == '/api/runtime/backends':
        return handler.reply(200, {'backends': handler.server.application.backends.describe()})
    if path == '/api/messages':
        return handler.reply(200, {'messages': handler.server.application.communication.messages()})
    if path == '/api/capabilities':
        return handler.reply(200, {'capabilities': caps.describe()})
    if path == '/api/activity':
        params = urllib.parse.parse_qs(urllib.parse.urlsplit(handler.path).query)
        def value(name, default):
            return params.get(name, [default])[0]
        return handler.reply(200, handler.server.executions.list(
            kind=value('kind', 'all'), status=value('status', 'all'),
            query=value('q', ''), limit=int(value('limit', '200'))))
    if path == '/api/timeline':
        params = urllib.parse.parse_qs(urllib.parse.urlsplit(handler.path).query)
        days = int(params.get('days', ['30'])[0])
        return handler.reply(200, build_timeline(handler.server.store, days=days))
    if path.startswith('/api/activity/'):
        parts = path[len('/api/activity/'):].split('/')
        key = urllib.parse.unquote(parts[0])
        if len(parts) == 3 and parts[1] == 'artifacts':
            artifact = handler.server.executions.artifact(key, parts[2])
            if not artifact:
                return handler.reply(404, {'error': '产物不存在或当前不可读取'})
            name, content = artifact
            return handler.reply(200, content, 'application/octet-stream',
                headers={'Content-Disposition': "attachment; filename*=UTF-8''" + urllib.parse.quote(name, safe='')})
        row = handler.server.executions.detail(key) if len(parts) == 1 else None
        return handler.reply(200 if row else 404, row or {'error': '执行记录不存在'})
    if path == "/api/state":
        store = handler.server.store
        return handler.reply(200, {
            "settings": store.settings(), "summary": store.summary(),
            "items": item_views(store), "reminders": store.list_rows("reminders", 300),
            "runs": store.list_rows("runs", 200),
            "busy": bool(handler.server.worker and handler.server.worker.poll() is None),
            "database": str(store.path), "schedule": "Windows 计划任务 · 每天 03:00",
            "tunnel_url": handler.server.tunnel.snapshot()['url'],
            "tunnel": handler.server.tunnel.snapshot(),
            "progress_events": store.list_rows("progress_events", 100),
            "sync_jobs": store.list_rows("reminder_jobs", 100),
            "work_tasks": handler.server.repository.rows("work_tasks"),
            "work_runs": handler.server.repository.rows("work_runs"),
            "notifications": handler.server.repository.rows("work_notifications"),
            "task_schedules": handler.server.repository.rows("task_schedules"),
            "task_counts": handler.server.repository.counts(),
            "auto": handler.server.auto.snapshot(),
            "dashboard": execution_metrics(store),
            "task_view": task_views(store),
            "model_policy": ModelFallback(store).snapshot(store.settings()),
        })
    if path.startswith('/api/executions/'):
        row = execution_view(handler.server.store, urllib.parse.unquote(path.rsplit('/',1)[-1]))
        return handler.reply(200 if row else 404, row or {'error':'执行记录不存在'})
    if path.startswith('/api/definitions/'):
        key = urllib.parse.unquote(path.rsplit('/',1)[-1])
        views = task_views(handler.server.store, limit=None)
        definition = next((d for d in views['definitions'] if d['id']==key), None)
        if definition is None:
            return handler.reply(404, {'error':'任务不存在'})
        history = [r for r in views['executions'] if r.get('definition_id')==key]
        return handler.reply(200, {'task':definition,'executions':history[:100],'total':len(history)})
    if path.startswith("/api/runs/"):
        row = handler.server.store.run_detail(path.rsplit("/", 1)[-1])
        return handler.reply(200 if row else 404, row or {"error": "运行记录不存在"})
    files = {"/": ("index.html", "text/html; charset=utf-8"),
             "/app.js": ("app.js", "application/javascript; charset=utf-8"),
             "/execution.js": ("execution.js", "application/javascript; charset=utf-8"),
             "/execution.css": ("execution.css", "text/css; charset=utf-8"),
             "/timeline.js": ("timeline.js", "application/javascript; charset=utf-8"),
             "/timeline.css": ("timeline.css", "text/css; charset=utf-8"),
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
        return handler.reply(404, {"error": "页面不存在"})
    name, content_type = files[path]
    body = (BASE / "static" / name).read_bytes() if content_type == "image/png" else (BASE / "static" / name).read_text(encoding="utf-8")
    if name in ("index.html","fish.html"):
        body = body.replace("{{TOKEN}}", handler.server.token).replace("{{HEADER}}", "X-Reminder-Token")
    return handler.reply(200, body if isinstance(body, bytes) else body.encode(), content_type)


def post(handler, path, body):
    if path == '/api/activity/verify':
        if set(body) != {'id','accepted','evidence'} or not isinstance(body['id'], str):
            raise ValueError('请提供执行编号、验收结果和依据')
        return handler.reply(200, {'run': handler.server.application.verify_run(body['id'], body['accepted'], body['evidence'])})
    if path == '/api/activity/cancel':
        if set(body) != {'id'} or not isinstance(body['id'], str):
            raise ValueError('请提供执行记录标识')
        return handler.reply(200, handler.server.application.cancel_run(body['id']))
    if path in ('/api/tunnel/start', '/api/tunnel/stop'):
        if body:
            raise ValueError('此操作不需要额外参数')
        if path.endswith('/start'):
            if not handler.server.remote_password:
                raise ValueError('请先配置访问口令，再开启公网访问')
            return handler.reply(202, {'tunnel': handler.server.tunnel.start()})
        return handler.reply(200, {'tunnel': handler.server.tunnel.stop()})
    if path.startswith('/api/fish/'):
        action=path.rsplit('/',1)[-1]
        if action not in ('chat','memory','quiet','hide','show','exit'):raise ValueError('不支持的小鱼操作')
        try:return handler.reply(200, fish_request(action,body, service=handler.server.fish_service()))
        except RuntimeError as exc:return handler.reply(503, {'error':str(exc)})
    if path == '/api/tasks/delete':
        if set(body) != {'task_id'} or not isinstance(body.get('task_id'), str):
            raise ValueError('请提供 task_id')
        task_id = body['task_id'].removeprefix('task:')
        return handler.reply(200, {'result': handler.server.application.invoke('task.delete', {'task_id': task_id})})
    if path == '/api/schedules/delete':
        if set(body) != {'id'} or not isinstance(body.get('id'), str):
            raise ValueError('请提供计划标识')
        schedule_id = body['id'].removeprefix('schedule:')
        return handler.reply(200, {'result': handler.server.application.invoke('schedule.delete', {'id': schedule_id})})
    if path == '/api/capabilities/execute':
        if set(body) - {'name', 'args', 'confirm'} or not isinstance(body.get('name'), str):
            raise ValueError('请提供能力和参数')
        return handler.reply(200, {'result': handler.server.application.invoke(
            body['name'], body.get('args') or {}, InvocationContext('web', confirmed=body.get('confirm') is True))})
    if path == '/api/schedule':
        if set(body) - {'id', 'times'} or not isinstance(body.get('id'), str):
            raise ValueError('请提供定时任务和检查时刻')
        return handler.reply(200, {'schedule': handler.server.application.update_schedule(body['id'], body['times'])})
    if path == "/api/settings":
        return handler.reply(200, {"settings": handler.server.application.save_settings(body)})
    if path == '/api/items/progress':
        if set(body) != {'item_id','action','request_key','observed_at'} or not isinstance(body['item_id'],str) or body['action'] not in ('complete','reopen'):
            raise ValueError('请提供事项、complete/reopen、request_key 和 observed_at')
        if not isinstance(body['request_key'],str) or not body['request_key'] or not isinstance(body['observed_at'],str) or not body['observed_at']:
            raise ValueError('操作标识和时间不能为空')
        return handler.reply(200, handler.server.application.progress(body))
    if path == "/api/auto/create":
        task = handler.server.application.create_agent(body)
        return handler.reply(201, {"task": task})
    if path in ("/api/auto/start", "/api/auto/stop"):
        valid_keys = {"task_id", "rounds"} if path.endswith("/start") else {"task_id"}
        if "task_id" not in body or not set(body) <= valid_keys or not isinstance(body["task_id"], str):
            raise ValueError("请提供 task_id")
        task_id = body["task_id"]
        task = (handler.server.application.start_agent(task_id, body.get('rounds')) if path.endswith('/start')
                else handler.server.application.stop_agent(task_id))
        return handler.reply(200, {"task": task})
    if path == '/api/definitions/trigger':
        if set(body) != {'definition_id', 'request_key', 'preview'}:
            raise ValueError('请提供任务标识、操作标识和预览方式')
        return handler.reply(202, handler.server.application.trigger(**body))
    if path == "/api/tasks/create":
        return handler.reply(201, {'task': handler.server.application.create_task(body)})
    if path == "/api/tasks/cancel":
        if set(body) != {"task_id"} or not isinstance(body["task_id"], str):
            raise ValueError("请提供 task_id")
        return handler.reply(200, {"task": handler.server.application.invoke("task.cancel", body)})
    if path == "/api/run":
        if set(body) != {"apply"} or type(body["apply"]) is not bool:
            raise ValueError("apply 必须为布尔值")
        with handler.server.worker_lock:
            if handler.server.worker and handler.server.worker.poll() is None:
                return handler.reply(409, {'error': '已有检查正在运行'})
            return handler.reply(202, handler.server.application.scan(body['apply']))
    return handler.reply(404, {"error": "接口不存在"})
