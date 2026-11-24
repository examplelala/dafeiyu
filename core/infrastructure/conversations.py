"""Conversation and idempotent action journal; it never invokes business tools."""
import hashlib
import json


class ConversationRepository:
    def __init__(self, store, clock):
        self.store, self.clock = store, clock

    def record(self, context, role, text, refs=None):
        stamp = self.clock()
        with self.store.connect() as db:
            db.execute('INSERT OR IGNORE INTO conversations(id,source,actor,created_at,updated_at) VALUES(?,?,?,?,?)', (context.conversation_id, context.source, context.actor, stamp, stamp))
            db.execute('UPDATE conversations SET updated_at=? WHERE id=?', (stamp, context.conversation_id))
            key = hashlib.sha256((context.conversation_id + ':' + context.request_id + ':' + role).encode()).hexdigest()
            db.execute('''INSERT OR IGNORE INTO conversation_messages
                (id,conversation_id,role,text,request_id,refs,created_at) VALUES(?,?,?,?,?,?,?)''',
                (key, context.conversation_id, role, text, context.request_id, json.dumps(refs or {}, ensure_ascii=False), stamp))

    def claim_action(self, context, name, args, ordinal=0):
        fingerprint = hashlib.sha256(json.dumps(args, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        key = hashlib.sha256((context.conversation_id + ':' + context.request_id + ':' + name + ':' + str(ordinal)).encode()).hexdigest()
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM action_requests WHERE id=?', (key,)).fetchone()
            if row:
                if row['args_hash'] != fingerprint:
                    raise ValueError('同一请求的工具参数已变化，请查询原操作结果，不能重复创建')
                if row['status'] == 'completed':
                    return key, json.loads(row['result'])
                return key, {'error': row['error'] or '该操作已受理但尚未确认结果，请查询原任务，不重复创建。', 'action_id': key, 'status': row['status']}
            db.execute("INSERT INTO action_requests(id,conversation_id,request_id,name,args_hash,status,created_at) VALUES(?,?,?,?,?,'running',?)",
                       (key, context.conversation_id, context.request_id, name, fingerprint, self.clock()))
        return key, None

    def finish_action(self, key, result, error=''):
        with self.store.connect() as db:
            db.execute('UPDATE action_requests SET status=?,result=?,error=? WHERE id=?',
                       ('failed' if error else 'completed', json.dumps(result, ensure_ascii=False), error, key))

    def actions(self, conversation_id, limit=20):
        with self.store.connect() as db:
            return [dict(row) for row in db.execute('SELECT * FROM action_requests WHERE conversation_id=? ORDER BY rowid DESC LIMIT ?', (conversation_id, limit))]

    def messages(self, conversation_id, limit=12):
        with self.store.connect() as db:
            rows = db.execute('SELECT role,text FROM conversation_messages WHERE conversation_id=? ORDER BY rowid DESC LIMIT ?',
                              (conversation_id, limit)).fetchall()
        return [{'role': row['role'], 'content': row['text']} for row in reversed(rows)]

    def recent(self, prefixes, limit=2000):
        """Chronological transcript of matching conversations, across prefixes."""
        prefixes = tuple(prefixes or ())
        if not prefixes:
            return []
        clause = ' OR '.join("conversation_id LIKE ? ESCAPE '\\'" for _ in prefixes)
        patterns = tuple(prefix.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
                         for prefix in prefixes)
        with self.store.connect() as db:
            rows = db.execute('SELECT role,text,created_at FROM conversation_messages WHERE ' + clause
                              + ' ORDER BY rowid DESC LIMIT ?',
                              patterns + (int(limit),)).fetchall()
        return [{'role': row['role'], 'text': row['text'], 'created_at': row['created_at']}
                for row in reversed(rows)]
