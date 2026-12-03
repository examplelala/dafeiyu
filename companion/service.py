"""Fish capabilities hosted by the workbench; no extra listener or process."""
import datetime as dt
import os
import secrets
import threading
import time

from .common import DATA, PetClient, memory, save_memory, secret, read_json, write_json, stamp
from .events import EventFeed, Observer
from .feishu_chat import FeishuChatBridge
from .memory_store import save_entries, summary as memory_summary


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

    def bind_application(self, application, notification_replies=None):
        self.application = application
        self.notification_replies = notification_replies
        # Retired random conversations must not emerge from an old outbox.
        with application.store.connect() as db:
            db.execute("UPDATE message_deliveries SET status='quiet',updated_at=? "
                       "WHERE status IN ('pending','retry') AND message_id IN "
                       "(SELECT id FROM message_intents WHERE kind='proactive')", (stamp(),))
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
            raise ValueError('小鱼对话已关闭，请使用大小姐。')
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

    def model_reply(self, body):
        return 410, {'error': '小鱼对话已关闭，请使用大小姐。', 'code': 'fish_chat_retired'}, 'application/json; charset=utf-8'

    def card_reply(self, route, text, message_id):
        if self.notification_replies is None:
            raise RuntimeError('通知回复通道尚未连接')
        return self.notification_replies(route, text, message_id)
