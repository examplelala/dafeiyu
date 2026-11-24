"""Fish capabilities hosted by the workbench; no extra listener or process."""
import datetime as dt
import os
import secrets
import threading
import time

from .common import DATA, PetClient, memory, save_memory, secret, read_json, write_json
from .events import EventFeed, Observer
from .model_proxy import generate, anthropic_stream, GatewayError
from .feishu_chat import FeishuChatBridge
from .context import system_context
from .memory_store import SYSTEM_BUDGET, TRANSCRIPT_BUDGET, redact, save_entries, summary as memory_summary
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
                deadline_seconds=request.get('_remaining_seconds',50), max_chars=SYSTEM_BUDGET),
            max_chars=SYSTEM_BUDGET)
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
            current = memory()
            return {'memory': {key: current.get(key, '') for key in ('name', 'user_name', 'notes')},
                    'memory_summary': memory_summary(), 'events': self.feed.rows(),
                    'preferences': read_json(DATA/'preferences.json', {}), 'pet': self.health()['pet']}
        if action == 'history' and body is None:
            return self.pet.history()
        if action == 'chat':
            text = body.get('text', '')
            if set(body) != {'text'} or not isinstance(text, str) or not 1 <= len(text.strip()) <= 2000:
                raise ValueError('请发送 1–2000 字的消息')
            return self.pet.chat(text.strip())
        if action == 'memory':
            payload = dict(body)
            entry_text = payload.pop('entry_text', '')
            if not isinstance(entry_text, str):
                raise ValueError('记忆内容格式不合适')
            saved = save_memory(payload)
            added = 0
            if entry_text.strip():
                title = next((line.strip() for line in entry_text.splitlines() if line.strip()), '手写记忆')
                added = save_entries([{'category': 'other', 'title': title, 'text': entry_text.strip(),
                                       'source': '小鱼对话'}])['added']
            try:
                config = self.pet.call('/dsh-pet-7340/config')
                pets = config['main']['pets']
                for pet in pets:
                    if pet['id'] == 'main':
                        pet['name'] = saved['name']
                self.pet.call('/dsh-pet-7340/pet-config', {'entry': 'main', 'pets': pets})
            except Exception:
                pass
            return {'memory': {key: saved.get(key, '') for key in ('name', 'user_name', 'notes')},
                    'memory_summary': memory_summary(), 'added': added}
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

    @staticmethod
    def _native_messages():
        data = read_json(DATA / 'pet-home/dsh-pet/memory.json', {}) or {}
        node = data
        for _ in range(3):
            if not isinstance(node, dict):
                return []
            if isinstance(node.get('messages'), list):
                return node['messages']
            node = node.get('main')
        return []

    @staticmethod
    def _epoch(value):
        if isinstance(value, (int, float)):
            return float(value) / 1000 if value > 10**11 else float(value)
        if isinstance(value, str) and value:
            try:
                return dt.datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp()
            except ValueError:
                return 0.0
        return 0.0

    def full_history(self, body):
        """Every preserved chat turn, newest kept first when the budget is tight."""
        rows = []
        for message in self._native_messages():
            if not isinstance(message, dict):
                continue
            role, content = message.get('role'), message.get('content')
            if role in ('user', 'assistant') and isinstance(content, str) and content.strip():
                rows.append({'role': role, 'content': redact(content, 12000),
                             'at': self._epoch(message.get('ts')), 'sources': {'native'}})
        try:
            recent = self.application.conversations.recent(
                ('fish:owner', 'fish:card:', 'fish:task:'), limit=2000)
        except Exception:
            recent = []
        for message in recent:
            role, content = message.get('role'), message.get('text')
            if role in ('user', 'assistant') and isinstance(content, str) and content.strip():
                rows.append({'role': role, 'content': redact(content, 12000),
                             'at': self._epoch(message.get('created_at')), 'sources': {'journal'}})
        # The pet and the workbench keep the same turn in two files. Collapse
        # only near-simultaneous copies: a phrase repeated at another time is
        # real conversation and must survive.
        unique, groups = [], {}
        def same_turn(left, right):
            if not left['at'] or not right['at']:
                return True
            return abs(left['at'] - right['at']) <= 300
        for row in rows:
            key = (row['role'], ' '.join(row['content'].split()))
            group = groups.setdefault(key, [])
            # Match each mirror only once. Identical phrases within either
            # source are real turns, even when they occur seconds apart.
            duplicate = next((item for item in group
                              if item['sources'].isdisjoint(row['sources']) and same_turn(item, row)), None)
            if duplicate is not None:
                duplicate['sources'].update(row['sources'])
                if row['at'] and not duplicate['at']:
                    duplicate['at'] = row['at']
                continue
            group.append(row)
            unique.append(row)
        kept, used, omitted = [], 0, 0
        # Stable chronological sorting preserves DSH-PET's user/assistant order
        # when it gives both messages the same completion timestamp.
        ordered = sorted(unique, key=lambda item: item['at'])
        for index, row in enumerate(reversed(ordered)):
            size = len(row['content']) + 1
            if used + size > TRANSCRIPT_BUDGET:
                # Everything older is left out too; counting all of it keeps
                # the injected note literally true.
                omitted = len(ordered) - index
                break
            kept.append({'role': row['role'], 'content': row['content']})
            used += size
        kept.reverse()
        if omitted:
            kept.insert(0, {'role': 'user',
                            'content': '[更早的 %d 条聊天因上下文预算未注入]' % omitted})
        current = next((m.get('content') for m in reversed(body.get('messages') or [])
                        if isinstance(m, dict) and m.get('role') == 'user'), '')
        if isinstance(current, list):
            current = '\n'.join(block.get('text', '') for block in current
                                if isinstance(block, dict) and block.get('type') == 'text')
        if isinstance(current, str) and current.strip():
            current = redact(current, 12000)
            if not kept or kept[-1].get('role') != 'user' or kept[-1].get('content') != current:
                kept.append({'role': 'user', 'content': current})
        return kept or list(body.get('messages') or [])

    def model_reply(self, body):
        self.last_user_at = time.time()
        kind = 'application/json; charset=utf-8'
        if not self.model_lock.acquire(blocking=False):
            return 429, {'type': 'error', 'error': {'type': 'rate_limit_error',
                        'message': '小鱼正在回复上一句话，请稍等'}}, kind
        try:
            if self.application is not None:
                original = body.get('messages')
                body = dict(body, messages=self.full_history(body))
                # Retries carry the same pet-side slice; the enlarged history
                # must not change the request identity used for deduplication.
                result = self.application.chat(body, self.reasoner.generate,
                    progress_factory=self.chat_progress, deadline_seconds=120,
                    fingerprint_messages=original)
            else:
                result = generate(body)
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
