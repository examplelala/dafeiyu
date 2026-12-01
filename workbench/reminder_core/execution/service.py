"""One execution read/control contract over the existing work and Claude backends.

Legacy evidence is read as-is. GETs never generate new history or rerun tasks.
"""
import hashlib
import json
import re
from pathlib import Path

from .events import CliEvidence, Recorder, public_data
from .. import inspection
from ..settings import parse_time
from core.infrastructure.runtime_repository import runtime
from core.infrastructure.messaging_repository import communications
from ..settings import now

MAX_LOG_BYTES = 2 * 1024 * 1024
MAX_EVENTS = 500


def decode(value, default=None):
    try:
        return json.loads(value) if value else ({} if default is None else default)
    except (ValueError, TypeError):
        return {} if default is None else default


def elapsed(start, end):
    try:
        return max(0, round((parse_time(end) - parse_time(start)).total_seconds(), 2))
    except (ValueError, TypeError, AttributeError):
        return None


def reference(key):
    kind, _, identity = key.partition(':')
    if kind not in ('work', 'auto') or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', identity):
        return None
    return kind, identity


class ExecutionService:
    def __init__(self, store):
        self.store = store

    def _query(self, db, kind, identity=None, status='all', query='', limit=200):
        if kind == 'work':
            sql = '''SELECT r.id,r.task_id,r.claim_token,r.status,r.started_at,r.finished_at,
                     r.result,r.error,r.cost_usd,t.title,t.action,t.params,t.origin,t.request_key,t.status AS task_status,
                     t.claim_token AS active_claim_token,t.notify,t.requested_for FROM work_runs r
                     JOIN work_tasks t ON t.id=r.task_id'''
        else:
            sql = '''SELECT r.*,t.title,t.prompt,t.cwd,t.status AS task_status,
                     t.model AS preferred_model,t.rounds AS active_round FROM auto_turns r
                     JOIN auto_tasks t ON t.id=r.task_id'''
        where, args = [], []
        if identity:
            where.append('r.id=?')
            args.append(identity)
        if status == 'issues':
            where.append("r.status IN ('failed','partial','interrupted','expired','retry')")
        elif status != 'all':
            where.append('r.status=?')
            args.append(status)
        if query:
            where.append("t.title LIKE ? ESCAPE '\\'")
            escaped = query.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
            args.append('%' + escaped + '%')
        if where:
            sql += ' WHERE ' + ' AND '.join(where)
        count = db.execute('SELECT count(*) FROM (' + sql + ')', args).fetchone()[0]
        rows = db.execute(sql + ' ORDER BY r.started_at DESC,r.id DESC LIMIT ?', (*args, limit)).fetchall()
        return count, [dict(row) for row in rows]

    @staticmethod
    def _summary(kind, row):
        result = decode(row.get('result')) if kind == 'work' else {}
        if not isinstance(result, dict):
            result = {}
        model = result.get('model_used') if kind == 'work' else row.get('model')
        scan = kind == 'work' and inspection.is_inspection(row)
        summary = inspection.result_summary(result, row['status']) if scan else             str(result.get('summary') or result.get('text') or row.get('result') or '')[:500]
        outcome_label = '本轮已结束' if kind == 'auto' and row['status'] == 'completed' else None
        outcome_status = row['status']
        if kind == 'work' and row['action'] == 'mcd' and isinstance(result.get('stores'), list):
            from mcd_check import result_summary
            summary = result_summary(result)
        if kind == 'work' and row['status'] == 'completed':
            if result.get('status') == 'skipped':
                outcome_label, outcome_status = '已跳过', 'paused'
            elif result.get('status') == 'uncertain':
                outcome_label, outcome_status = '结果待确认', 'partial'
            elif row['action'] == 'mcd' and isinstance(result.get('stores'), list):
                if result.get('errors'):
                    outcome_label, outcome_status = '部分完成', 'partial'
                elif not result.get('successful_stores'):
                    outcome_label = '门店未营业' if result['stores'] else '附近无门店'
                    outcome_status = 'paused'
                elif result.get('hit'):
                    outcome_label = '发现优惠'
        requested_for = row.get('requested_for') if kind == 'work' else None
        return public_data({
            'id': kind + ':' + row['id'], 'native_id': row['id'], 'kind': kind,
            'task_id': row['task_id'], 'title': inspection.display_title(row) if scan else row['title'],
            'status': row['status'],
            'started_at': row['started_at'], 'finished_at': row.get('finished_at'),
            'duration_seconds': elapsed(row['started_at'], row.get('finished_at')),
            'cost_usd': row.get('cost_usd'), 'model': model,
            'backend': 'Claude Code' if kind == 'auto' else {'query': '公开来源查询', 'scan': '事项扫描', 'notify': '定时通知', 'mcd': '麦当劳优惠检查', 'location': '城市定位（已移除）'}.get(row['action'], row['action']),
            'round': row.get('round'), 'error': row.get('error') or '',
            'summary': summary,
            'can_stop': row['status'] == 'running' and row['task_status'] == 'running' and
                (row['round'] == row['active_round'] if kind == 'auto' else row['claim_token'] == row['active_claim_token']),
            'outcome_label': outcome_label, 'outcome_status': outcome_status,
            'requested_for': requested_for,
            'start_delay_seconds': elapsed(requested_for, row['started_at']) if requested_for else None,
        })

    def list(self, kind='all', status='all', query='', limit=200):
        if kind not in ('all', 'work', 'auto'):
            raise ValueError('执行类型无效')
        if status not in ('all', 'issues', 'running', 'completed', 'failed', 'cancelled', 'expired', 'interrupted', 'partial', 'retry'):
            raise ValueError('执行状态无效')
        if type(limit) is not int or not 1 <= limit <= 200:
            raise ValueError('记录数量应为 1–200')
        if not isinstance(query, str) or len(query) > 200:
            raise ValueError('搜索内容过长')
        records, total = [], 0
        with self.store.connect() as db:
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            for source, table in (('work', 'work_runs'), ('auto', 'auto_turns')):
                if kind not in ('all', source) or table not in tables:
                    continue
                count, rows = self._query(db, source, status=status, query=query, limit=limit)
                total += count
                records.extend(self._summary(source, row) for row in rows)
        records.sort(key=lambda r: (r['started_at'], r['id']), reverse=True)
        return {'records': records[:limit], 'total': total, 'limit': limit}

    def _legacy_cli(self, row):
        events, warnings = [], []
        root = (self.store.path.parent / 'auto-state' / row['task_id']).resolve()
        attempts = decode(row.get('model_attempts'), [])
        paths = [a.get('log_path') for a in attempts if isinstance(a, dict)] if isinstance(attempts, list) else []
        paths.append(row.get('log_path'))
        for raw_path in dict.fromkeys(p for p in paths if isinstance(p, str) and p):
            path = Path(raw_path)
            try:
                if not path.resolve().is_relative_to(root) or path.suffix != '.jsonl':
                    warnings.append('日志路径不在本任务的事件目录内，未读取。')
                    continue
                with path.open('rb') as stream:
                    raw = stream.read(MAX_LOG_BYTES + 1)
            except OSError:
                warnings.append('部分历史事件日志当前不可读取。')
                continue
            if len(raw) > MAX_LOG_BYTES:
                warnings.append('历史事件日志超过读取上限，当前仅展示部分记录。')
            def emit(title, status='completed', data=None, step_id=None, event_key=None):
                events.append({'step_id': step_id, 'title': title, 'status': status,
                               'at': None, 'data': public_data(data or {}), 'origin': 'cli_log'})
            parser = CliEvidence(emit, path.stem)
            for line in raw[:MAX_LOG_BYTES].splitlines():
                if len(events) >= MAX_EVENTS:
                    warnings.append('事件较多，当前仅展示部分记录。')
                    break
                try:
                    parser.consume(json.loads(line))
                except (ValueError, UnicodeError, TypeError, AttributeError):
                    continue
        return events, warnings

    @staticmethod
    def _steps(events, run_status):
        steps = {}
        for event in events:
            key = event['step_id']
            if key not in steps:
                steps[key] = {'id': key, 'title': event['title'], 'status': event['status'],
                              'started_at': event.get('at'), 'finished_at': None, 'data': {},
                              'origin': event.get('origin', 'recorded')}
            step = steps[key]
            step['status'] = event['status']
            if event['status'] != 'running':
                step['finished_at'] = event.get('at')
            if isinstance(event.get('data'), dict):
                step['data'].update(event['data'])
        for step in steps.values():
            if step['status'] == 'running' and run_status != 'running':
                step['status'] = 'incomplete'
                step['note'] = '该步骤没有记录到结束事件。'
            step['duration_seconds'] = elapsed(step['started_at'], step['finished_at'])
        return list(steps.values())

    @staticmethod
    def _artifact_path(cwd, path):
        if not cwd or not path or not isinstance(path, str):
            return None
        root = Path(cwd).resolve()
        candidate = Path(path)
        candidate = (candidate if candidate.is_absolute() else root / candidate).resolve()
        if not candidate.is_relative_to(root):
            return None
        sensitive = {'.git', '.ssh', '.aws', '.codex', 'auth.json', 'manager.key', 'bridge.key', 'remote-access.key'}
        if any(p.lower() in sensitive or p.lower() == '.env' or p.lower().startswith('.env.') for p in candidate.relative_to(root).parts):
            return None
        return candidate

    def detail(self, key):
        ref = reference(key)
        if not ref:
            return None
        kind, identity = ref
        with self.store.connect() as db:
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if ('work_runs' if kind == 'work' else 'auto_turns') not in tables:
                return None
            _, rows = self._query(db, kind, identity=identity, limit=1)
            if not rows:
                return None
            row = rows[0]
            events = []
            if 'execution_events' in tables:
                stored = db.execute('SELECT * FROM execution_events WHERE run_key=? ORDER BY seq DESC LIMIT ?', (key, MAX_EVENTS + 1)).fetchall()
                for event in reversed(stored[:MAX_EVENTS]):
                    events.append(dict(event) | {'data': decode(event['data'])})
            notifications = []
            if kind == 'work':
                from ..manual_trigger import definition_owner
                owner = dict(row, id=row['task_id'])
                schedules = db.execute('SELECT id FROM task_schedules').fetchall()
                definition_id = definition_owner(owner, schedules)
                notifications = [dict(n) | {'channel': 'feishu'} for n in db.execute(
                    'SELECT id,status,text,attempts,recipient,message_id,error,created_at,updated_at FROM work_notifications WHERE run_id=? ORDER BY created_at', (identity,))]
        result = self._summary(kind, row)
        result['warnings'] = []
        result['event_limit'] = MAX_EVENTS
        if len(events) == MAX_EVENTS:
            result['warnings'].append('事件较多，当前仅展示最近的部分记录。')
        if not events and kind == 'auto':
            events, result['warnings'] = self._legacy_cli(row)
        result['coverage'] = ('cli_log' if events[0].get('origin') == 'cli_log' else 'recorded') if events else 'summary'
        if not events:
            events = [{'step_id': 'history', 'title': '历史执行摘要', 'status': row['status'],
                       'at': None, 'origin': 'history', 'data': {}}]
        result['steps'] = self._steps(events, row['status'])
        work_result = decode(row['result']) if kind == 'work' else {}
        work_result = work_result if isinstance(work_result, dict) else {}
        params = decode(row.get('params'))
        params = params if isinstance(params, dict) else {}
        if kind == 'work' and row['action'] == 'mcd' and isinstance(work_result.get('stores'), list):
            work_result = work_result | {'summary': result['summary']}
        result['result'] = public_data(work_result if kind == 'work' else row['result'])
        result['notifications'] = public_data(notifications)
        origins = {'manual': '用户创建', 'web': '工作台', 'schedule': '计划调度', 'scan': '扫描安排', 'capability': '能力请求'}
        result['trigger'] = '持续执行 · 第 %s 轮' % row['round'] if kind == 'auto' else ('手动执行' if params.get('_manual') else origins.get(row.get('origin'), row.get('origin')) or '任务调度')
        result['definition_id'] = definition_id if kind == 'work' else None
        result['cwd'] = row.get('cwd')
        result['goal'] = public_data(row.get('prompt') or params.get('question') or row['title'])
        result['model_attempts'] = public_data(decode(row.get('model_attempts'), []) if kind == 'auto' else work_result.get('model_attempts', []))
        artifacts = {}
        if kind == 'auto':
            for step in result['steps']:
                raw_path = step['data'].get('artifact_path')
                path = self._artifact_path(row['cwd'], raw_path)
                if path is None:
                    continue
                identifier = hashlib.sha256((key + '|' + str(path)).encode()).hexdigest()[:24]
                try:
                    available, size = path.is_file(), path.stat().st_size
                except OSError:
                    available, size = False, None
                artifacts[identifier] = {'id': identifier, 'name': path.name,
                    'path': str(path.relative_to(Path(row['cwd']).resolve())), 'available': available,
                    'size_bytes': size, 'evidence': '成功的文件工具调用；当前文件可能在后续执行中继续变化',
                    'url': '/api/activity/' + key + '/artifacts/' + identifier}
        result['artifacts'] = list(artifacts.values())
        result['outcome_note'] = ('本轮或批次结束不等于目标已验收完成。' if kind == 'auto' else '执行结果与消息投递状态分别记录。')
        committed = runtime(self.store, now).get(key)
        result['runtime'] = public_data(committed) if committed else None
        result['messages'] = [public_data(message) for message in communications(self.store, now).messages(run_id=key)]
        if committed:
            result['status'] = committed['status']
            result['verification'] = committed['verification']
            result['conversation_id'] = committed['conversation_id']
        return result

    def artifact(self, key, artifact_id):
        detail = self.detail(key)
        if not detail:
            return None
        artifact = next((a for a in detail['artifacts'] if a['id'] == artifact_id), None)
        if not artifact:
            return None
        path = self._artifact_path(detail['cwd'], artifact['path'])
        if path is None:
            return None
        try:
            with path.open('rb') as stream:
                content = stream.read(MAX_LOG_BYTES + 1)
        except OSError:
            return None
        if len(content) > MAX_LOG_BYTES:
            raise ValueError('文件超过 2 MB，请在任务目录中打开')
        return artifact['name'], content

    def cancel(self, key, task_service, auto):
        detail = self.detail(key)
        if not detail:
            raise ValueError('执行记录不存在')
        if not detail['can_stop']:
            raise ValueError('该执行当前不能停止')
        if detail['kind'] == 'auto':
            auto.stop(detail['task_id'])
            message = '已请求停止整个 AI 任务，正在结束当前轮次。'
        else:
            task_service.cancel(detail['task_id'])
            message = '任务已取消，进行中的只读调用可能稍后结束；结果不会再产生通知。'
        Recorder(self.store, key).emit('用户请求停止', 'cancelled', {'message': message}, step_id='cancel')
        return {'id': key, 'message': message}
