"""Bounded, durable execution evidence. Observability never changes business outcomes."""
import json
import logging
import re
import uuid

from ..settings import now

LOG = logging.getLogger(__name__)
SECRET_KEY = re.compile(r'^(?:api[_-]?key|authorization|password|secret|access[_-]?token|auth[_-]?token|token|credentials)$', re.I)


def public_data(value, depth=0):
    if depth > 6:
        return '[内容过深，已省略]'
    if isinstance(value, dict):
        return {str(k): '[已隐藏]' if SECRET_KEY.fullmatch(str(k)) else public_data(v, depth + 1)
                for k, v in list(value.items())[:80]}
    if isinstance(value, (list, tuple)):
        return [public_data(v, depth + 1) for v in value[:80]]
    if isinstance(value, str):
        value = re.sub(r'(?i)\bBearer\s+[^\s"\'<>]+', 'Bearer [已隐藏]', value)
        value = re.sub(r'\bsk-[A-Za-z0-9_-]{12,}', '[已隐藏]', value)
        value = re.sub(r'(?i)(\b(?:[A-Z_]*(?:API_KEY|AUTH_TOKEN|ACCESS_TOKEN|PASSWORD|SECRET)|api_key|token)\b["\']?\s*[:=]\s*["\']?)[^\s"\'&,}]+', r'\1[已隐藏]', value)
        return value if len(value) <= 8000 else value[:8000] + '\n[内容已截断]'
    return value if value is None or isinstance(value, (bool, int, float)) else str(value)[:1000]


def init_schema(db):
    db.execute('''CREATE TABLE IF NOT EXISTS execution_events (
        seq INTEGER PRIMARY KEY AUTOINCREMENT, run_key TEXT NOT NULL,
        event_key TEXT NOT NULL, step_id TEXT NOT NULL, title TEXT NOT NULL,
        status TEXT NOT NULL, at TEXT, data TEXT NOT NULL DEFAULT '{}',
        UNIQUE(run_key,event_key))''')
    db.execute('CREATE INDEX IF NOT EXISTS idx_execution_events_run ON execution_events(run_key,seq)')


class Recorder:
    def __init__(self, store, run_key, clock=now, on_event=None):
        self.store, self.run_key, self.clock = store, run_key, clock
        self.on_event = on_event

    def emit(self, title, status='completed', data=None, step_id=None, event_key=None):
        step_id = step_id or uuid.uuid4().hex
        inserted = 0
        try:
            with self.store.connect() as db:
                inserted = db.execute('''INSERT OR IGNORE INTO execution_events
                    (run_key,event_key,step_id,title,status,at,data) VALUES(?,?,?,?,?,?,?)''',
                    (self.run_key, event_key or uuid.uuid4().hex, step_id, title, status,
                     self.clock(), json.dumps(public_data(data or {}), ensure_ascii=False))).rowcount
        except Exception:
            LOG.exception('Could not record execution evidence for %s', self.run_key)
        if inserted and self.on_event is not None:
            try:
                self.on_event(title, status=status, data=data, step_id=step_id, event_key=event_key)
            except Exception:
                LOG.exception('Could not mirror execution evidence for %s', self.run_key)
        return step_id


class CliEvidence:
    """Only tool calls/results and lifecycle metadata; no inferred steps or reasoning blocks."""
    def __init__(self, emit, attempt):
        self.emit, self.attempt, self.tools = emit, attempt, {}

    def consume(self, event):
        if not isinstance(event, dict):
            return
        kind = event.get('type')
        message = event.get('message') or {}
        blocks = message.get('content', []) if isinstance(message, dict) else []
        for block in blocks if isinstance(blocks, list) else []:
            if not isinstance(block, dict):
                continue
            if block.get('type') == 'tool_use' and kind == 'assistant':
                identity = str(block.get('id') or '')
                if not identity or identity in self.tools:
                    continue
                name = str(block.get('name') or '工具调用')
                arguments = block.get('input') if isinstance(block.get('input'), dict) else {}
                self.tools[identity] = (name, arguments)
                self.emit(name, 'running', {'tool': name, 'input': arguments},
                          step_id=self.attempt + ':' + identity, event_key=self.attempt + ':' + identity + ':start')
            elif block.get('type') == 'tool_result' and kind == 'user':
                identity = str(block.get('tool_use_id') or '')
                tool = self.tools.get(identity)
                if not tool:
                    continue
                name, arguments = tool
                data = {'tool': name, 'output': block.get('content', '')}
                if not block.get('is_error') and name in ('Write', 'Edit', 'MultiEdit') and isinstance(arguments.get('file_path'), str):
                    data['artifact_path'] = arguments['file_path']
                self.emit(name, 'failed' if block.get('is_error') else 'completed', data,
                          step_id=self.attempt + ':' + identity, event_key=self.attempt + ':' + identity + ':finish')
        if kind == 'system' and event.get('subtype') == 'init':
            self.emit('执行后端已连接', data={'model': event.get('model')},
                      event_key=self.attempt + ':init', step_id=self.attempt + ':init')
        if kind == 'result':
            failed = event.get('is_error') or event.get('subtype') != 'success'
            self.emit('执行后端返回', 'failed' if failed else 'completed',
                      {'cost_usd': event.get('total_cost_usd'), 'duration_ms': event.get('duration_ms'),
                       'subtype': event.get('subtype')},
                      event_key=self.attempt + ':result', step_id=self.attempt + ':result')
