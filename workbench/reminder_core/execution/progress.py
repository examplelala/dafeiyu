"""Mirror execution evidence into one collapsible Feishu progress card.

Layout follows cc-connect's progress_card.go: a single card per run, folded by
default, updated in place, and frozen with the final state. Observability is
best effort and must never change the execution outcome.
"""
import json
import hashlib
import logging
import threading
import time

from ..settings import now

UPDATE_INTERVAL = 1.2
MAX_ENTRIES = 200
LOG = logging.getLogger(__name__)
TOOL_LABELS = {'search_web': '搜索公开网页', 'query_public': '创建公开信息查询',
               'get_execution': '读取执行记录', 'read_tasks': '查询事项与任务',
               'create_reminder': '创建提醒', 'create_agent_task': '创建 AI 任务',
               'start_agent_task': '启动 AI 任务', 'cancel_task': '取消任务',
               'update_item': '更新事项', 'search_conversations': '搜索聊天记录',
               'read_conversation': '读取聊天记录'}


def _channel():
    from core.channels import feishu
    return feishu


class ProgressMirror:
    def __init__(self, run_key, task, channel, clock=now):
        self.run_key = run_key
        self.title = str(task.get('title') or '执行任务')[:120]
        self.channel = channel
        self.clock = clock
        self.agent = '小鱼'
        self.chat_id = ''
        self.config = {}
        self.routes = None
        self.message_id = ''
        self.entries = []
        self.state = 'running'
        self.truncated = False
        self.expanded = False
        self.page = 0
        self.started_at = self.clock()
        self.finished_at = ''
        self.last_sync = 0.0
        self.lock = threading.Lock()

    @classmethod
    def start(cls, run_key, task, channel=None, clock=now):
        # Only chat-initiated queries get a card; scheduled scans stay quiet.
        if task.get('action') != 'query':
            return None
        if not str(task.get('conversation_id') or '').startswith('fish:'):
            return None
        try:
            mirror = cls(run_key, task, channel or _channel(), clock)
            mirror.open()
            return mirror
        except Exception:
            return None

    @classmethod
    def start_chat(cls, context, text, channel=None, clock=now):
        if not str(context.conversation_id).startswith('fish:'):
            return None
        if isinstance(text, list):
            text = '\n'.join(b.get('text', '') for b in text if isinstance(b, dict))
        title = str(text).split('\n\n[配图]')[0].strip().split('\n')[0][:70] or '处理聊天请求'
        identity = hashlib.sha256((context.conversation_id + ':' + context.request_id).encode()).hexdigest()
        try:
            mirror = cls('chat:' + identity, {'title': title}, channel or _channel(), clock)
            mirror.open()
            return mirror
        except Exception:
            LOG.warning('Could not open chat progress card', exc_info=False)
            return None

    def open(self):
        self.config = self.channel.load_config()
        if not self.config.get('enabled') or not self.config.get('chat_id'):
            raise RuntimeError('feishu disabled')
        self.chat_id = self.config['chat_id']
        self.routes = self.channel.thread_store(self.config)
        existing = self.routes.find_progress_run(self.run_key)
        if existing:
            self.message_id = existing['message_id']
            self.chat_id = existing['chat_id']
            self.title = existing['title'] or self.title
            self.agent = existing['agent'] or self.agent
            self.state = existing['state']
            self.truncated = bool(existing['truncated'])
            self.expanded = bool(existing['expanded'])
            self.page = int(existing['page'] or 0)
            self.started_at = existing['started_at']
            self.finished_at = existing['finished_at']
            try:
                self.entries = json.loads(existing['entries'] or '[]')
            except ValueError:
                self.entries = []
            return
        receipt = self.channel.send_card_payload(
            self.render(), 'progress:' + self.run_key,
            metadata={'kind': 'progress', 'card_type': 'progress', 'run_key': self.run_key,
                      'title': self.title},
            config=self.config)
        self.message_id = receipt.message_id
        self.routes.insert_progress(self.message_id, self.run_key, self.chat_id,
                                    self.title, self.agent, self.started_at)

    def render(self):
        from core.channels.feishu_cards import progress_card
        return progress_card(agent=self.agent, title=self.title, entries=list(self.entries),
                             state=self.state, expanded=self.expanded, page=self.page,
                             truncated=self.truncated, started_at=self.started_at,
                             finished_at=self.finished_at, now_text=self.clock(),
                             run_key=self.run_key)

    @staticmethod
    def detail(data):
        if not isinstance(data, dict):
            return ''
        output = data.get('output')
        if isinstance(output, dict):
            if output.get('error'):
                return str(output['error'])[:200]
            if isinstance(output.get('results'), list):
                return '返回 ' + str(len(output['results'])) + ' 条结果' + (
                    ' · ' + str(output['engine']) if output.get('engine') else '')
            return str(output.get('summary') or output.get('status') or output.get('id') or '已返回结果')[:200]
        arguments = data.get('input')
        if isinstance(arguments, dict):
            return str(arguments.get('query') or arguments.get('title') or arguments.get('id') or '')[:200]
        for key in ('error', 'url', 'model', 'status'):
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()[:200]
        return ''

    def record(self, title, status='completed', data=None, step_id=None, event_key=None):
        entry = {'title': TOOL_LABELS.get(title, str(title))[:120], 'status': status,
                 'kind': 'error' if status == 'failed' else
                         'tool_use' if status == 'running' else 'tool_result',
                 'detail': self.detail(data)}
        with self.lock:
            if self.state != 'running':
                return
            self.entries.append(entry)
            if len(self.entries) > MAX_ENTRIES:
                self.entries = self.entries[-MAX_ENTRIES:]
                self.truncated = True
        self.sync(force=status == 'failed')

    def finish(self, status):
        with self.lock:
            if self.state != 'running':
                return
            self.state = ('failed' if status in ('failed', 'error', 'interrupted') else
                          'partial' if status == 'partial' else 'completed')
            self.finished_at = self.clock()
        self.sync(force=True)

    def sync(self, force=False):
        try:
            with self.lock:
                if not force and time.monotonic() - self.last_sync < UPDATE_INTERVAL:
                    return
            with self.routes.progress_lock(self.message_id):
                with self.lock:
                    if not force and time.monotonic() - self.last_sync < UPDATE_INTERVAL:
                        return
                    self.last_sync = time.monotonic()
                    self.routes.update_progress(self.message_id,
                        entries=json.dumps(self.entries, ensure_ascii=False), state=self.state,
                        truncated=int(self.truncated), finished_at=self.finished_at)
                    row = self.routes.find_progress(self.message_id)
                    self.expanded, self.page = bool(row['expanded']), row['page']
                    card = self.render()
                self.channel.update_card_payload(self.message_id, card, config=self.config)
        except Exception:
            LOG.warning('Could not update progress card for %s', self.run_key, exc_info=False)
