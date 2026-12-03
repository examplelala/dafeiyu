"""Paged, incremental chat views over the durable bridge event journal.

The journal remains the source of truth. Superseded streaming frames are only
decoded when needed, and bounded in-memory projections can always be rebuilt.
"""
from collections import OrderedDict
import hashlib
import json
import threading


class WindowHistory:
    PAGE_SIZE = 20
    CACHE_BYTES = 32 * 1024 * 1024

    def __init__(self, service):
        self.service = service
        self.cache = OrderedDict()
        self.cache_bytes = 0
        self.lock = threading.Lock()

    @staticmethod
    def validate(limit, before, after, start):
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError('历史条数无效')
        for value in (before, after, start):
            if value is not None and (type(value) is not int or not 0 <= value <= 2**63 - 1):
                raise ValueError('历史游标无效')
        if before is not None and after is not None:
            raise ValueError('不能同时翻页和增量同步')
        if start is not None and after is None:
            raise ValueError('起点需要增量游标')

    def snapshot(self, identity, *, limit=PAGE_SIZE, before=None, after=None, start=None, revision=None):
        from .local_windows import ACTIVE, encode
        self.validate(limit, before, after, start)
        with self.service.store.connect() as db:
            # One consistent read transaction keeps the cursor and data together.
            db.execute('BEGIN')
            window = self.service.window(identity, db, archived=True)
            cursor = db.execute('SELECT COALESCE(MAX(seq),0) FROM local_window_events WHERE window_id=?', (identity,)).fetchone()[0]
            incremental = after is not None and after <= cursor and start is not None
            where, args = 't.window_id=?', [identity]
            if incremental:
                where += ' AND t.rowid>=?'
                args.append(start)
            elif before is not None:
                where += ' AND t.rowid<?'
                args.append(before)
            # Metadata never reads image bodies or streaming payloads.
            sql = '''SELECT t.rowid AS ordering,t.id,t.status,t.error,t.finished_at,
                (SELECT COALESCE(MAX(e.seq),0) FROM local_window_events e WHERE e.window_id=t.window_id AND e.turn_id=t.id) AS version
                FROM local_window_turns t WHERE ''' + where + ' ORDER BY t.rowid DESC'
            rows = [dict(r) for r in db.execute(sql if incremental else sql + ' LIMIT ?', args if incremental else args + [limit + 1])]
            if incremental and sum(r['version'] > after for r in rows) > 100:
                # A long-absent page recovers through a bounded latest page.
                return self.snapshot(identity, limit=limit)
            has_older = len(rows) > limit if not incremental else False
            if not incremental:
                rows = rows[:limit]
            rows.reverse()
            first = rows[0]['ordering'] if rows else before
            if incremental and first is not None:
                has_older = bool(db.execute('SELECT 1 FROM local_window_turns WHERE window_id=? AND rowid<? LIMIT 1', (identity, first)).fetchone())
            pushes = [dict(r) for r in db.execute('''SELECT p.turn_id,d.status,d.receipt,d.error FROM local_window_pushes p
                JOIN message_deliveries d ON d.message_id=p.message_id AND d.channel='feishu' WHERE p.window_id=?''', (identity,))]
            stable_window = {k: v for k, v in window.items() if k != 'updated_at'}
            signature = hashlib.sha256(encode([stable_window, rows, pushes]).encode()).hexdigest()
            result = {'window': window, 'pushes': pushes, 'cursor': cursor, 'connected': self.service.connected,
                      'revision': signature, 'has_older': has_older, 'before': first, 'delta': incremental}
            if incremental and revision == signature:
                return dict(result, unchanged=True)
            latest = db.execute('SELECT id,status FROM local_window_turns WHERE window_id=? ORDER BY rowid DESC LIMIT 1', (identity,)).fetchone()
            permission = submitted = None
            if latest and latest['status'] in ACTIVE:
                prompt = db.execute("SELECT seq,payload FROM local_window_events WHERE window_id=? AND turn_id=? AND kind='permission' ORDER BY seq DESC LIMIT 1", (identity, latest['id'])).fetchone()
                if prompt:
                    permission = json.loads(prompt['payload'])
                    answer = db.execute("SELECT payload FROM local_window_events WHERE window_id=? AND turn_id=? AND kind='permission_submitted' AND seq>? ORDER BY seq DESC LIMIT 1", (identity, latest['id'], prompt['seq'])).fetchone()
                    if answer:
                        submitted = json.loads(answer['payload'])
            turns, messages = [], []
            for meta in rows:
                # Reconciliation can change the latest status without a journal
                # frame, so the latest turn is always checked on a changed view.
                if incremental and meta['version'] <= after and (not latest or meta['id'] != latest['id']):
                    continue
                turn, rendered = self.turn(db, window, meta)
                turns.append(turn)
                messages.extend(rendered)
            return dict(result, turns=turns, messages=messages, permission=permission, permission_submitted=submitted)

    def turn(self, db, window, meta):
        from .local_windows import (progress_content, turn_duration, claude_context_remaining,
                                    antigravity_context_remaining, reply_footer_lines, encode)
        key = (window['id'], window.get('agent_session_id'), tuple(meta.values()))
        with self.lock:
            cached = self.cache.get(key)
            if cached:
                self.cache.move_to_end(key)
                return cached[0]
        turn = dict(db.execute('SELECT rowid AS position,* FROM local_window_turns WHERE window_id=? AND id=?', (window['id'], meta['id'])).fetchone())
        images = json.loads(turn.pop('images'))
        base = '/api/local-windows' if window['agent_id'] == 'daxiaojie' else '/api/agents/' + window['agent_id'] + '/windows'
        turn_id = turn['id']
        messages = [{'id': 'user:' + turn_id, 'turn_id': turn_id, 'sender': 'user', 'type': 'text', 'text': turn['text'],
                     'images': [f'{base}/{window["id"]}/media/{turn_id}/input/{i}' for i in range(len(images))]}]
        events = db.execute('''SELECT seq,kind FROM local_window_events WHERE window_id=? AND turn_id=?
            AND kind IN ('preview_start','update_message','reply_stream','delete_message','reply','card','buttons','image','file') ORDER BY seq DESC''', (window['id'], turn_id)).fetchall()
        progress = preview = None
        preview_resolved = turn['status'] in ('completed', 'failed', 'stopped', 'interrupted')
        notes, media = [], []
        for event in events:
            kind, seq = event['kind'], event['seq']
            if kind == 'delete_message':
                preview_resolved = True
                continue
            if kind in ('image', 'file'):
                # Do not decode base64 attachment bodies to render a link.
                name = db.execute("SELECT json_extract(payload,'$.file_name') FROM local_window_events WHERE seq=?", (seq,)).fetchone()[0]
                media.append({'id': 'event:' + str(seq), 'turn_id': turn_id, 'sender': 'bot', 'type': kind,
                              'text': name or '附件', 'url': f'{base}/{window["id"]}/media/{turn_id}/{seq}/0'})
                continue
            streaming = kind in ('preview_start', 'update_message', 'reply_stream')
            if streaming and progress is not None and preview_resolved:
                continue
            payload = json.loads(db.execute('SELECT payload FROM local_window_events WHERE seq=?', (seq,)).fetchone()[0])
            text = payload.get('content') or payload.get('full_text') or ''
            if not streaming and payload.get('card'):
                text = '\n'.join(str(e.get('content') or e.get('text') or '') for e in payload['card'].get('elements', []))
            decoded = progress_content(text)
            if decoded is not None:
                if progress is None:
                    progress = decoded
                    # A native progress update supersedes an earlier preview.
                    # Newer ordinary reply_stream frames were handled above.
                    preview_resolved = True
            elif streaming:
                if not preview_resolved:
                    preview = {'id': 'preview:' + turn_id, 'turn_id': turn_id, 'sender': 'bot', 'type': 'text', 'text': text}
                    preview_resolved = True
            elif text and text != turn['final_text'] and len(notes) < 200:
                notes.append({'kind': 'info', 'text': text})
        records = dict(progress or {'items': list(reversed(notes)), 'truncated': False})
        records.update(state=turn['status'], duration=turn_duration(turn))
        messages.extend(reversed(media))
        messages.append({'id': 'progress:' + turn_id, 'turn_id': turn_id, 'sender': 'bot', 'type': 'progress', 'progress': records})
        if turn['status'] in ('completed', 'failed', 'stopped', 'interrupted'):
            text = turn['final_text'] or turn['error'] or ('任务已停止' if turn['status'] == 'stopped' else '本轮没有文字结果')
            reader = claude_context_remaining if window['agent_id'] == 'daxiaojie' else antigravity_context_remaining
            context = reader(window.get('agent_session_id'), turn.get('finished_at'))
            message = {'id': 'result:' + turn_id, 'turn_id': turn_id, 'sender': 'bot', 'type': 'text', 'text': text,
                       'footer': reply_footer_lines(window['agent_id'], records.get('duration'), context)}
            if turn['status'] != 'completed' or not turn['final_text']:
                message.update(type='card', card={'title': '执行状态', 'markdown': text, 'color': 'orange'})
            messages.append(message)
        elif preview:
            messages.append(preview)
        value = (turn, messages)
        size = len(encode(value).encode())
        if size <= self.CACHE_BYTES:
            with self.lock:
                old = self.cache.pop(key, None)
                if old:
                    self.cache_bytes -= old[1]
                self.cache[key] = (value, size)
                self.cache_bytes += size
                while self.cache_bytes > self.CACHE_BYTES or len(self.cache) > 256:
                    _, (_, removed) = self.cache.popitem(last=False)
                    self.cache_bytes -= removed
        return value
