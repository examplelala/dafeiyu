"""HTTP routes. Auth, sockets and framing belong to serve.py, not here."""
import base64
import binascii
import json
import re
import threading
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
from .pages import LOGIN_PAGE, login_page, local_window_destination, login_destination
from .assets import serve_asset, version_links
from .state import page_state
from . import agent_chat, agent_avatars, agent_events
from .chat_artifacts import ArtifactStore, CONTENT_CSP, VISUAL_CSP, standalone, visual_document


PET_ANIMATIONS = (BASE.parent / 'companion' / 'runtime' / 'node_modules'
                  / 'dsh-pet' / 'assets' / 'webm').resolve()
# Regenerated 1280x720 clips (gitignored, optional). Falls back to the 640x360 set.
PET_HD_ANIMATIONS = (BASE.parent / 'companion' / 'runtime' / 'dsh-pet-hd' / 'webm').resolve()


def serve_animation(handler, path, prefix, root):
    name = urllib.parse.unquote(path[len(prefix):])
    if not name.endswith(".webm") or "/" in name or "\\" in name:
        return handler.reply(404, {"error": "动画不存在"})
    asset = (root / name).resolve()
    if asset.parent != root or not asset.is_file():
        return handler.reply(404, {"error": "动画不存在"})
    return serve_asset(handler, asset, "video/webm")


# The tank page cannot call the standalone pet directly (different origin and
# it requires a local token), so route the request through the fish adapter.
_pet_lock = threading.Lock()
_pet_hides = 0              # tank pages currently asking the pet to step aside
_pet_display_before = None  # display mode to restore, e.g. desktop / web / none


def pet_display(service, visible):
    """Tuck the always-on-top desktop pet away while a tank page is in front.

    Hiding is reference-counted so several tank tabs do not fight: the display
    mode captured on the first hide is restored when the last page leaves.
    """
    global _pet_hides, _pet_display_before
    with _pet_lock, service.lifecycle_lock:
        try:
            pet = service.pet
            if visible:
                if _pet_hides == 0:
                    return {'ok': True}
                _pet_hides -= 1
                if _pet_hides == 0:
                    pet.call('/dsh-pet-7340/pet-display',
                             {'id': 'main', 'display': _pet_display_before or 'desktop'})
                    _pet_display_before = None
                return {'ok': True}
            config = pet.call('/dsh-pet-7340/config')
            entry = config.get('main') if isinstance(config, dict) else None
            pets = entry.get('pets') if isinstance(entry, dict) else None
            if not pets:
                return {'ok': False}
            if _pet_hides == 0:
                _pet_display_before = pets[0].get('display') or 'desktop'
            pet.call('/dsh-pet-7340/pet-display', {'id': pets[0].get('id', 'main'), 'display': 'web'})
            _pet_hides += 1
            return {'ok': True}
        except (RuntimeError, OSError, ValueError, TypeError, KeyError):
            return {'ok': False}


def capability_context(server):
    return caps.Context(server.task_service, server.repository, server.store)


def get(handler, path):
    if path == '/api/notifications':
        from .notifications import recent_notifications
        return handler.reply(200, recent_notifications(handler.server.store), headers={'Cache-Control': 'no-store'})
    if path == '/api/assistant/tools':
        from .assistant_tools import schemas
        return handler.reply(200, schemas(handler.server.application))

    if path == '/api/agents/hakimi/windows' or path.startswith('/api/agents/hakimi/windows/'):
        from .local_window_routes import handle
        return handle(handler, path, agent_id='hakimi',prefix='/api/agents/hakimi/windows')

    if path == '/api/agents/daxiaojie/capabilities':
        catalog = json.loads((BASE / 'agent-capabilities.json').read_text(encoding='utf-8'))
        return handler.reply(200, catalog, headers={'Cache-Control': 'no-store'})
    if path in ('/api/location', '/location-provider', '/location-update'):
        from .location_routes import get as location_get
        return location_get(handler, path)
    if path == "/api/local-windows" or path.startswith("/api/local-windows/"):
        from .local_window_routes import handle
        return handle(handler, path)
    if path == '/api/manager/credits':
        return handler.reply(200, handler.server.manager_credits.snapshot())
    if path == '/file-pdf':
        body = version_links((BASE / 'static' / 'file-pdf.html').read_text(encoding='utf-8'), BASE / 'static')
        csp = ("default-src 'none'; script-src 'self'; worker-src 'self'; connect-src 'self'; "
               "style-src 'self'; img-src 'self' blob: data:; font-src 'self' blob: data:; "
               "frame-ancestors 'self'; base-uri 'none'; form-action 'none'")
        return handler.reply(200, body.encode(), 'text/html; charset=utf-8',
                             headers={'Content-Security-Policy': csp, 'Referrer-Policy': 'no-referrer'})
    pdf_asset = re.fullmatch(r'/vendor/pdfjs-6\.5\.438/(pdf(?:\.worker)?\.min\.mjs|(?:cmaps|standard_fonts)/[A-Za-z0-9_.-]+)', path)
    if pdf_asset:
        asset = BASE / 'static' / 'vendor' / 'pdfjs-6.5.438' / pdf_asset[1]
        if not asset.is_file():
            return handler.reply(404, {'error': '预览资源不存在'})
        mime = 'application/javascript; charset=utf-8' if asset.suffix == '.mjs' else 'application/octet-stream'
        return serve_asset(handler, asset, mime)
    if path.startswith('/api/files/'):
        from .file_routes import handle
        return handle(handler, path)
    if path.startswith('/api/inspection/'):
        from .input_routes import handle
        return handle(handler, path)
    if path in ('/visual-preview/diagram', '/visual-preview/chart'):
        return handler.reply(200, visual_document(path.rsplit('/', 1)[-1]).encode(), 'text/html; charset=utf-8',
            headers={'Content-Security-Policy': VISUAL_CSP, 'Referrer-Policy': 'no-referrer'})
    artifact = re.fullmatch(r'/(api/chat-artifacts|artifacts)/([a-f0-9]{32})(/content)?', path)
    if artifact:
        store = ArtifactStore(handler.server.store.path.parent)
        item = store.read(artifact[2])
        if item is None:
            return handler.reply(404, {'error': '展示不存在或已被移除'})
        if artifact[1] == 'api/chat-artifacts':
            if artifact[3]:
                return handler.reply(404, {'error': '接口不存在'})
            return handler.reply(200, store.receipt(item))
        if artifact[3]:
            return handler.reply(200, store.content(item).encode(), 'text/html; charset=utf-8',
                headers={'Content-Security-Policy': VISUAL_CSP if item['kind'] in ('diagram', 'chart') else CONTENT_CSP, 'Referrer-Policy': 'no-referrer'})
        return handler.reply(200, standalone(item).encode(), 'text/html; charset=utf-8')
    if path == "/login":
        query=urllib.parse.parse_qs(urllib.parse.urlsplit(handler.path).query)
        identity=query.get('window',[''])[0]
        location=query.get('location',[''])[0]
        if handler.authenticated():
            return handler.redirect(login_destination(identity, location))
        return handler.reply(200, login_page(window_id=identity, location=location).encode(), "text/html; charset=utf-8")
    if path in ('/api/fish/state','/api/fish/history'):
        try:return handler.reply(200, fish_request(path.rsplit('/',1)[-1], service=handler.server.fish_service()))
        except RuntimeError as exc:return handler.reply(503, {'error':str(exc)})
    if path == '/api/agents' or path.startswith('/api/agents/'):
        # serve.Handler enforces the configured host and authenticated session.
        # Agent chats use the same owner login as the rest of the workbench.
        parts = path[len('/api/agents'):].strip('/').split('/')
        if not parts or parts == ['']:
            return handler.reply(200, {'agents': agent_chat.list_agents(hide_bailong=handler.server.local_windows().enabled), 'features': {'local_windows': handler.server.local_windows().enabled, 'local_window_agents': ['daxiaojie'] if handler.server.local_windows().enabled else []}})
        try:
            if len(parts) == 2 and parts[1] == 'avatar':
                info = agent_chat.agent(parts[0])
                if info.get('text_only'):
                    return handler.reply(404, {'error': '文本箱没有助手头像'})
                body, content_type = agent_avatars.avatar(info['project'])
                return handler.reply(200, body, content_type,
                    headers={'Cache-Control': 'private, max-age=3600'})
            if len(parts) == 4 and parts[1] == 'images':
                agent_chat.agent(parts[0])
                try:
                    body, content_type = agent_chat.image(parts[0], parts[2], parts[3])
                except ValueError as exc:
                    return handler.reply(400, {'error': str(exc)})
                # Image keys are immutable, so repeat views come from the browser cache.
                return handler.reply(200, body, content_type,
                    headers={'Cache-Control': 'private, max-age=31536000, immutable'})
            if len(parts) == 2 and parts[1] == 'state':
                return handler.reply(200, agent_chat.state(parts[0], title_lookup=handler.server.application.history.native_names))
            if len(parts) == 2 and parts[1] == 'quota':
                return handler.reply(200, agent_chat.quota(parts[0]))
            if len(parts) == 2 and parts[1] == 'events':
                if agent_chat.agent(parts[0]).get('text_only'):
                    return handler.reply(404, {'error': '文本箱使用飞书历史同步'})
                return agent_events.stream(handler, parts[0], handler.server.agent_events())
            if len(parts) == 2 and parts[1] == 'messages':
                params = urllib.parse.parse_qs(urllib.parse.urlsplit(handler.path).query)
                try: limit = int(params.get('limit', ['50'])[0])
                except ValueError: limit = 50
                data = agent_chat.messages(parts[0], limit=limit)
                if agent_chat.agent(parts[0]).get('text_only'):
                    return handler.reply(200, data | {'cursor': 0})
                return handler.reply(200, data | handler.server.agent_events().snapshot(parts[0], data['messages']))
        except ValueError:
            return handler.reply(404, {'error': '未知的助手'})
        except RuntimeError as exc:
            return handler.reply(503, {'error': str(exc)})
        return handler.reply(404, {'error': '接口不存在'})
    if path.startswith('/api/history/'):
        parts = path[len('/api/history/'):].split('/')
        if len(parts) not in (2,3) or parts[0] not in ('codex','claude') or parts[1] != 'sessions':
            return handler.reply(404, {'error':'聊天记录接口不存在'})
        params = urllib.parse.parse_qs(urllib.parse.urlsplit(handler.path).query)
        def value(name, default):
            return params.get(name, [default])[0]
        service = handler.server.application.history
        if len(parts) == 3:
            result = service.detail(parts[0], parts[2], limit=int(value('limit','80')), offset=int(value('offset','0')))
            return handler.reply(200 if result else 404, result or {'error':'会话不存在'})
        return handler.reply(200, service.sessions(parts[0], query=value('q',''),
            environment=value('environment','all'), actor=value('actor','all'), project_filter=value('project','all'),
            limit=int(value('limit','50')), offset=int(value('offset','0')), refresh=value('refresh','0') == '1'))
    if path == '/api/runtime/backends':
        return handler.reply(200, {'backends': handler.server.application.backends.describe()})
    if path == '/api/messages':
        return handler.reply(200, {'messages': handler.server.application.communication.messages()})
    if path == '/api/capabilities':
        return handler.reply(200, {'capabilities': caps.describe()})
    if path == '/api/links':
        from reminder_core.links import report as link_report
        return handler.reply(200, link_report())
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
        params = urllib.parse.parse_qs(urllib.parse.urlsplit(handler.path).query)
        if 'view' in params:
            return handler.reply(200, page_state(handler.server, params['view'][0]))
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
    if path.startswith('/api/auto/'):
        return handler.reply(200, handler.server.auto.detail(urllib.parse.unquote(path.rsplit('/', 1)[-1])))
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
    if path.startswith("/pet-assets/"):
        return serve_animation(handler, path, "/pet-assets/", PET_ANIMATIONS)
    if path.startswith("/pet-hd/"):
        return serve_animation(handler, path, "/pet-hd/", PET_HD_ANIMATIONS)
    files = {"/": ("index.html", "text/html; charset=utf-8"),
             "/files": ("index.html", "text/html; charset=utf-8"),
             "/files.js": ("files.js", "application/javascript; charset=utf-8"),
             "/files.css": ("files.css", "text/css; charset=utf-8"),
             "/manager-credits.js": ("manager-credits.js", "application/javascript; charset=utf-8"),
             "/manager-credits.css": ("manager-credits.css", "text/css; charset=utf-8"),
             "/file-pdf.css": ("file-pdf.css", "text/css; charset=utf-8"),
             "/file-pdf.mjs": ("file-pdf.mjs", "application/javascript; charset=utf-8"),
             "/chat-markdown.js": ("chat-markdown.js", "application/javascript; charset=utf-8"),
             "/chat-visuals.js": ("chat-visuals.js", "application/javascript; charset=utf-8"),
             "/chat-visuals.css": ("chat-visuals.css", "text/css; charset=utf-8"),
             "/chat-artifacts.js": ("chat-artifacts.js", "application/javascript; charset=utf-8"),
             "/chat-artifacts.css": ("chat-artifacts.css", "text/css; charset=utf-8"),
             "/app.js": ("app.js", "application/javascript; charset=utf-8"),
             "/user-location.js": ("user-location.js", "application/javascript; charset=utf-8"),
             "/location-provider.js": ("location-provider.js", "application/javascript; charset=utf-8"),
             "/location-update.css": ("location-update.css", "text/css; charset=utf-8"),
             "/inspection-inputs.js": ("inspection-inputs.js", "application/javascript; charset=utf-8"),
             "/inspection-inputs.css": ("inspection-inputs.css", "text/css; charset=utf-8"),
             "/navigation.js": ("navigation.js", "application/javascript; charset=utf-8"),
             "/workspace.css": ("workspace.css", "text/css; charset=utf-8"),
             "/focus.css": ("focus.css", "text/css; charset=utf-8"),
             "/execution.js": ("execution.js", "application/javascript; charset=utf-8"),
             "/execution.css": ("execution.css", "text/css; charset=utf-8"),
             "/timeline.js": ("timeline.js", "application/javascript; charset=utf-8"),
             "/timeline.css": ("timeline.css", "text/css; charset=utf-8"),
             "/chat-history.js": ("chat-history.js", "application/javascript; charset=utf-8"),
             "/chat-history.css": ("chat-history.css", "text/css; charset=utf-8"),
             "/time-view.js": ("time-view.js", "application/javascript; charset=utf-8"),
             "/style.css": ("style.css", "text/css; charset=utf-8"),
             "/theme.css": ("theme.css", "text/css; charset=utf-8"),
             "/dashboard.css": ("dashboard.css", "text/css; charset=utf-8"),
             "/brand.svg": ("brand.svg", "image/svg+xml"),
             "/brand.png": ("brand.png", "image/png"),
             "/inbox-avatar.png": ("inbox-avatar.png", "image/png"),
             "/hakimi-avatar.png": ("hakimi-avatar.png", "image/png"),
             "/inbox-avatar.svg": ("inbox-avatar.svg", "image/svg+xml"),
             "/tank": ("tank.html", "text/html; charset=utf-8"),
             "/tank.css": ("tank.css", "text/css; charset=utf-8"),
             "/tank.js": ("tank.js", "application/javascript; charset=utf-8"),
             "/fish": ("index.html", "text/html; charset=utf-8"),
             "/fish-markdown.js": ("fish-markdown.js", "application/javascript; charset=utf-8"),
             "/notifications.js": ("notifications.js", "application/javascript; charset=utf-8"),
             "/notifications.css": ("notifications.css", "text/css; charset=utf-8"),
             "/fish.css": ("fish.css", "text/css; charset=utf-8"),
             "/local-windows.js": ("local-windows.js", "application/javascript; charset=utf-8"),
             "/local-windows.css": ("local-windows.css", "text/css; charset=utf-8"),
             "/agent-chat.js": ("agent-chat.js", "application/javascript; charset=utf-8"),
             "/agent-capabilities.js": ("agent-capabilities.js", "application/javascript; charset=utf-8"),
             "/agent-capabilities.css": ("agent-capabilities.css", "text/css; charset=utf-8"),
             "/agent-chat.css": ("agent-chat.css", "text/css; charset=utf-8")}
    if path not in files:
        return handler.reply(404, {"error": "页面不存在"})
    name, content_type = files[path]
    if name in ("index.html","tank.html"):
        body = (BASE / 'static' / name).read_text(encoding='utf-8')
        body = version_links(body, BASE / 'static')
        body = body.replace("{{TOKEN}}", handler.server.token).replace("{{HEADER}}", "X-Reminder-Token")
        return handler.reply(200, body.encode(), content_type)
    return serve_asset(handler, BASE / 'static' / name, content_type)


def post(handler, path, body):
    if path == '/api/research/create':
        return handler.reply(201, {'task': handler.server.application.create_research(body, InvocationContext('web'))})
    if path == '/api/assistant/tools/invoke':
        from .assistant_tools import invoke
        return handler.reply(200, invoke(handler.server.application, body))
    if path == '/api/fish/chat':
        return handler.reply(410, {'error': '小鱼对话已关闭，请使用大小姐。', 'code': 'fish_chat_retired'})

    if path == '/api/agents/hakimi/windows' or path.startswith('/api/agents/hakimi/windows/'):
        from .local_window_routes import handle
        return handle(handler, path, body, agent_id='hakimi',prefix='/api/agents/hakimi/windows')

    if path.startswith('/api/location/'):
        from .location_routes import post as location_post
        return location_post(handler, path, body)
    if path == "/api/local-windows" or path.startswith("/api/local-windows/"):
        from .local_window_routes import handle
        return handle(handler, path, body)
    if path.startswith('/api/files/'):
        from .file_routes import handle
        return handle(handler, path, body)
    if path.startswith('/api/inspection/'):
        from .input_routes import handle
        return handle(handler, path, body)
    if path == '/api/auto/answer':
        if set(body) != {'task_id', 'question_id', 'text', 'request_key'} or any(not isinstance(body[k], str) or not body[k] for k in body):
            raise ValueError('请提供任务、问题、回答和请求标识')
        if len(body['request_key']) > 160:
            raise ValueError('请求标识过长')
        return handler.reply(200, handler.server.application.answer_judge(body['task_id'], body['question_id'], body['text'], 'web:' + body['request_key'], source='web'))
    if path == '/api/activity/verify':
        if set(body) != {'id','accepted','evidence'} or not isinstance(body['id'], str):
            raise ValueError('请提供执行编号、验收结果和依据')
        return handler.reply(200, {'run': handler.server.application.verify_run(body['id'], body['accepted'], body['evidence'])})
    if path == '/api/activity/cancel':
        if set(body) != {'id'} or not isinstance(body['id'], str):
            raise ValueError('请提供执行记录标识')
        return handler.reply(200, handler.server.application.cancel_run(body['id']))
    if path in ('/api/pet/hide', '/api/pet/show'):
        if body:
            raise ValueError('此操作不需要额外参数')
        return handler.reply(200, pet_display(handler.server.fish_service(),
                                              not path.endswith('/hide')))
    if path in ('/api/tunnel/start', '/api/tunnel/stop'):
        if body:
            raise ValueError('此操作不需要额外参数')
        if path.endswith('/start'):
            if not handler.server.remote_password:
                raise ValueError('请先配置访问口令，再开启公网访问')
            return handler.reply(202, {'tunnel': handler.server.tunnel.start()})
        return handler.reply(200, {'tunnel': handler.server.tunnel.stop()})
    if path.startswith('/api/agents/') and path.endswith('/sessions/delete'):
        agent_id = path[len('/api/agents/'):-len('/sessions/delete')]
        if set(body) != {'session_id', 'agent_session_id'}:
            raise ValueError('请提供待删除的会话编号')
        try:
            result = agent_chat.delete_session(agent_id, body['session_id'], body['agent_session_id'])
            return handler.reply(200, result)
        except agent_chat.SessionConflict as exc:
            return handler.reply(409, {'error': str(exc)})
        except RuntimeError as exc:
            return handler.reply(503, {'error': str(exc)})
    if path.startswith('/api/agents/') and path.endswith('/send'):
        # POSTs have already passed session, origin and CSRF-token checks.
        agent_id = path[len('/api/agents/'):-len('/send')]
        try:
            agent_chat.agent(agent_id)
        except ValueError:
            return handler.reply(404, {'error': '未知的助手'})
        if not set(body) or not set(body) <= {'text', 'images'} or not isinstance(body.get('text'), str):
            raise ValueError('请提供消息内容 text')
        images = body.get('images')
        if images is not None:
            if not isinstance(images, list) or not all(isinstance(item, str) for item in images):
                raise ValueError('images 必须是 base64 图片列表')
            try:
                images = [base64.b64decode(item, validate=True) for item in images]
            except (ValueError, binascii.Error):
                raise ValueError('图片数据无法解析') from None
        if not body['text'].strip() and not images:
            raise ValueError('请提供消息内容 text')
        try:
            return handler.reply(200, agent_chat.send(agent_id, body['text'], images=images))
        except RuntimeError as exc:
            return handler.reply(503, {'error': str(exc)})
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
    if path == '/api/schedule/config':
        return handler.reply(200, {'config': handler.server.application.configure_scan(body)})
    if path == "/api/settings":
        return handler.reply(200, {"settings": handler.server.application.save_settings(body)})
    if path == '/api/access/password':
        if set(body) != {'password'} or not isinstance(body['password'], str):
            raise ValueError('请提供新访问口令')
        password = body['password'].strip()
        if any(char.isspace() for char in password):
            raise ValueError('新口令不能包含空白字符')
        if not 12 <= len(password) <= 128:
            raise ValueError('新口令需要 12-128 个字符')
        handler.server.set_password(password)
        return handler.reply(200, {'updated': True}, headers={'Set-Cookie': handler.session_cookie()})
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
