"""Fish capabilities hosted by the workbench; no extra listener or process."""
import os
import secrets
import threading
import time

from .common import DATA, PetClient, memory, save_memory, secret, read_json, write_json
from .events import EventFeed, Observer
from .model_proxy import generate, anthropic_stream, GatewayError
from .feishu_chat import FeishuChatBridge
from .context import system_context
from core.reasoning import ContextReasoner


class FishService:
    def __init__(self):
        self.token = secret()
        self.pet = PetClient()
        self.feed = EventFeed()
        self.model_lock = threading.Lock()
        self.lifecycle_lock = threading.RLock()
        self.stop = threading.Event()
        self.feishu_stop = threading.Event()
        self.observer = None
        self.closed = False
        self.last_user_at = 0
        self.feishu = None
        self.application = None

    def bind_application(self, application):
        self.application = application
        self.reasoner = ContextReasoner(lambda:system_context(application.store.path, include_workbench=False),
            lambda request, tools: generate(request, tools=tools, context='', config=application.store.settings(),
                deadline_seconds=request.get('_remaining_seconds',50)))
        self.feed = EventFeed(communications=application.communication,
            feedback=application.feedback.process, feishu_flush=application.flush_notifications)

    def authorized(self, supplied):
        return isinstance(supplied, str) and secrets.compare_digest(supplied, self.token)

    def health(self):
        try:
            pet = self.pet.health()
        except Exception:
            pet = {'ready': False}
        return {'service': 'workbench-fish', 'pid': os.getpid(), 'pet': pet,
                'active': bool(self.observer and self.observer.is_alive() and not self.stop.is_set()),
                'feishu':self.feishu.health() if self.feishu else {'enabled':False,'state':'inactive'}}

    def note_user(self):
        self.last_user_at = time.time()

    def recent_actions(self, since):
        return self.application.recent_actions(since) if self.application is not None else []

    def activate(self):
        with self.lifecycle_lock:
            if self.closed:
                raise RuntimeError('工作台正在关闭')
            self.pet.health()
            if self.observer and self.observer.is_alive():
                if self.stop.is_set():
                    raise RuntimeError('小鱼还在休息，请稍等一下再启动')
                return
            self.stop = threading.Event()
            self.observer = Observer(self.feed, self.stop, lambda: (self.model_lock.locked(), self.last_user_at))
            self.observer.start()
            self.start_feishu()
            self.feed.notify = self.feishu.notify if self.feishu.enabled and self.application is None else None

    def resume_if_running(self):
        self.start_feishu()
        try:
            self.activate()
        except Exception:
            pass  # A workbench restart must never require a running desktop pet.

    def start_feishu(self):
        if self.closed or self.feishu_stop.is_set():
            return
        if self.feishu is None:
            self.feishu = FeishuChatBridge(self.pet, self.feishu_stop, self.note_user,
                                           isolated_chat=self.card_reply,
                                           recent_actions=self.recent_actions)
            if self.feishu.enabled:
                self.feishu.start()

    def close(self):
        with self.lifecycle_lock:
            self.closed = True
            self.stop.set()
            self.feishu_stop.set()
            self.feed.notify = None
            if self.feishu:
                self.feishu.close()

    def operation(self, action, body=None):
        if action == 'state' and body is None:
            return {'memory': memory(), 'events': self.feed.rows(),
                    'preferences': read_json(DATA/'preferences.json', {}), 'pet': self.health()['pet']}
        if action == 'history' and body is None:
            return self.pet.history()
        if action == 'chat':
            text = body.get('text', '')
            if set(body) != {'text'} or not isinstance(text, str) or not 1 <= len(text.strip()) <= 2000:
                raise ValueError('请发送 1–2000 字的消息')
            return self.pet.chat(text.strip())
        if action == 'memory':
            saved = save_memory(body)
            try:
                config = self.pet.call('/dsh-pet-7340/config')
                pets = config['main']['pets']
                for pet in pets:
                    if pet['id'] == 'main':
                        pet['name'] = saved['name']
                self.pet.call('/dsh-pet-7340/pet-config', {'entry': 'main', 'pets': pets})
            except Exception:
                pass
            return {'memory': saved}
        if action == 'quiet':
            if set(body) != {'quiet'} or type(body['quiet']) is not bool:
                raise ValueError('请提供安静模式开关')
            prefs = {'muted_until': '9999-01-01T00:00:00+08:00' if body['quiet'] else ''}
            write_json(DATA/'preferences.json', prefs)
            return prefs
        if action in ('hide', 'show', 'exit'):
            if body:
                raise ValueError('此操作不需要参数')
            with self.lifecycle_lock:
                if action == 'exit':
                    self.pet.call('/shutdown', {})
                    self.stop.set()
                    # Only the companion stops. The workbench HTTP server remains alive.
                    return {'ok': True, 'message': '小鱼已退出，工作台和定时任务继续运行'}
                return self.pet.call('/dsh-pet-7340/pet-display', {
                    'id': 'main', 'display': 'web' if action == 'hide' else 'desktop'})
        raise ValueError('不支持的小鱼操作')

    def model_reply(self, body):
        self.last_user_at = time.time()
        kind = 'application/json; charset=utf-8'
        if not self.model_lock.acquire(blocking=False):
            return 429, {'type': 'error', 'error': {'type': 'rate_limit_error',
                        'message': '小鱼正在回复上一句话，请稍等'}}, kind
        try:
            result = (self.application.chat(body, self.reasoner.generate, progress_factory=self.chat_progress)
                      if self.application is not None else generate(body))
            if body.get('stream'):
                return 200, anthropic_stream(result), 'text/event-stream; charset=utf-8'
            return 200, result, kind
        except ValueError as exc:
            return 400, {'error': str(exc)}, kind
        except GatewayError as exc:
            return 503, {'type': 'error', 'error': {'type': 'api_error', 'message': str(exc)}}, kind
        finally:
            self.model_lock.release()

    def card_reply(self, route, text, message_id):
        if self.application is None:
            raise RuntimeError('工作台尚未连接')
        result = self.application.card_chat(route, text, message_id,
            lambda body, tools: generate(body, tools=tools, context='',
                config=self.application.store.settings(), deadline_seconds=body.get('_remaining_seconds', 50)),
            progress_factory=self.chat_progress)
        return {'text': '\n'.join(block.get('text', '') for block in result.get('content', []) if block.get('type') == 'text')}

    def chat_progress(self, context, text):
        from workbench.reminder_core.execution.progress import ProgressMirror
        return ProgressMirror.start_chat(context, text)
