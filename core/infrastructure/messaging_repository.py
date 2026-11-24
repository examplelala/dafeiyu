"""SQLite message, result-event and delivery repositories. No transport IO."""
import datetime as dt
import hashlib
import json
import uuid

def identity(value):
    return hashlib.sha256(value.encode()).hexdigest()

class SqliteMessages:
    def __init__(self, store, clock, policy=None):
        self.store, self.clock = store, clock

    @staticmethod
    def publish_in(db, intent, stamp, legacy_id=None):
        if not intent.text.strip() or not intent.channels or any(c not in ('web', 'feishu', 'desktop') for c in intent.channels):
            raise ValueError('发言内容或渠道无效')
        key = identity(intent.key)
        if db.execute('SELECT 1 FROM message_intents WHERE id=?', (key,)).fetchone():
            return key
        db.execute('''INSERT OR IGNORE INTO message_intents
            (id,dedup_key,kind,title,text,source,run_id,task_id,conversation_id,url,priority,created_at,expires_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)''',
            (key, intent.key, intent.kind, intent.title, intent.text, intent.source, intent.run_id,
             intent.task_id, intent.conversation_id, intent.url, intent.priority, stamp, intent.expires_at))
        if intent.metadata:
            db.execute('INSERT INTO message_metadata(message_id,payload) VALUES(?,?)',
                       (key, json.dumps(intent.metadata, ensure_ascii=False)))
        # A duplicate semantic message never gains new channels or changes content.
        for channel in intent.channels:
            expires = intent.expires_at
            if channel == 'desktop' or intent.kind == 'proactive':
                expires = min(filter(None, (expires, (dt.datetime.fromisoformat(stamp) + dt.timedelta(minutes=2)).isoformat())))
            db.execute('''INSERT OR IGNORE INTO message_deliveries
                (id,message_id,channel,status,available_at,expires_at,updated_at,legacy_id) VALUES(?,?,?,?,?,?,?,?)''',
                (identity(key + ':' + channel), key, channel, 'stored' if channel == 'web' else 'pending',
                 stamp, expires, stamp, legacy_id if channel == 'feishu' else None))
        return key

    def publish(self, intent):
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            return self.publish_in(db, intent, self.clock())

    def messages(self, run_id=None, limit=100, kinds=None):
        with self.store.connect() as db:
            query, args = 'SELECT * FROM message_intents', []
            predicates = []
            if run_id:
                predicates.append('run_id=?'); args.append(run_id)
            if kinds:
                predicates.append('kind IN (' + ','.join('?' for _ in kinds) + ')'); args.extend(kinds)
            if predicates:
                query += ' WHERE ' + ' AND '.join(predicates)
            rows = [dict(r) for r in db.execute(query + ' ORDER BY created_at DESC,rowid DESC LIMIT ?', (*args, limit))]
            for row in rows:
                row['deliveries'] = [dict(d) for d in db.execute('SELECT * FROM message_deliveries WHERE message_id=? ORDER BY channel', (row['id'],))]
                for delivery in row['deliveries']:
                    delivery['history'] = [dict(a) for a in db.execute('SELECT * FROM delivery_attempts WHERE delivery_id=? ORDER BY number', (delivery['id'],))]
            return rows


    def claim_delivery(self, channel, quiet, message_id, policy):
        return SqliteDeliveries(self, policy).claim(channel, quiet, message_id)

    def finish_delivery(self, row, status, error, target, receipt):
        return SqliteDeliveries(self).finish(row, status, error, target, receipt)

    def consume_results(self, composer, projection, run_id=None, limit=100):
        processed = []
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            sql, args = 'SELECT * FROM result_events WHERE processed_at IS NULL', []
            if run_id:
                sql += ' AND run_id=?'; args.append(run_id)
            for row in db.execute(sql + ' ORDER BY seq LIMIT ?', (*args, limit)).fetchall():
                facts = json.loads(row['payload'])
                intent = composer(facts)
                if intent and db.execute('SELECT 1 FROM message_suppressions WHERE task_id=?', (intent.task_id,)).fetchone():
                    intent = None
                if intent:
                    message_id = self.publish_in(db, intent, self.clock())
                    if projection:
                        projection(db, facts, message_id)
                db.execute('UPDATE result_events SET processed_at=? WHERE seq=?', (self.clock(), row['seq']))
                processed.append(row['id'])
        return processed

    def next_pending(self):
        with self.store.connect() as db:
            row = db.execute('''SELECT m.* FROM message_intents m WHERE EXISTS
                (SELECT 1 FROM message_deliveries d WHERE d.message_id=m.id AND d.channel!='web'
                 AND d.status IN ('pending','retry','sending') AND d.available_at<=?)
                ORDER BY m.priority,m.created_at,m.rowid LIMIT 1''', (self.clock(),)).fetchone()
            return dict(row) if row else None

class SqliteDeliveries:
    """Claim before external IO; commit every channel separately; uncertain IO never retries."""
    def __init__(self, repository, policy=None):
        self.store, self.clock, self.policy = repository.store, repository.clock, policy

    @staticmethod
    def project_legacy(db, row, status, stamp, error='', target=None, receipt=None, available_at=None):
        if row.get('legacy_id'):
            db.execute('''UPDATE work_notifications SET status=?,error=?,recipient=COALESCE(?,recipient),
                message_id=COALESCE(?,message_id),available_at=COALESCE(?,available_at),attempts=?,
                lease_until=NULL,updated_at=? WHERE id=?''',
                (status, error, target, receipt, available_at, row['attempts'], stamp, row['legacy_id']))

    def claim(self, channel, quiet=False, message_id=None):
        stamp = self.clock()
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            stale = [dict(r) for r in db.execute("SELECT * FROM message_deliveries WHERE channel=? AND status='sending' AND lease_until<?", (channel, stamp))]
            for row in stale:
                db.execute("UPDATE message_deliveries SET status='unknown',error='发送进程中断，结果待核对',updated_at=? WHERE id=?", (stamp, row['id']))
                db.execute("UPDATE delivery_attempts SET status='unknown',finished_at=?,error='发送进程中断，结果待核对' WHERE delivery_id=? AND status='sending'", (stamp, row['id']))
                self.project_legacy(db, row, 'unknown', stamp, '发送进程中断，结果待核对')
            sql = '''SELECT d.*,m.text,m.kind,m.title,m.source,m.url,m.created_at AS message_created_at,m.priority,m.run_id,m.task_id,COALESCE(mm.payload,'{}') AS metadata FROM message_deliveries d
                JOIN message_intents m ON m.id=d.message_id LEFT JOIN message_metadata mm ON mm.message_id=m.id WHERE d.channel=? AND d.status IN ('pending','retry') AND d.available_at<=?'''
            args = [channel, stamp]
            if message_id:
                sql += ' AND m.id=?'; args.append(message_id)
            for found in db.execute(sql + ' ORDER BY m.priority,m.created_at,d.rowid', args).fetchall():
                row = dict(found)
                skipped = self.policy.allowed(row, stamp, quiet)
                # Cancellation belongs to the task owner; delivery only reads that decision.
                if row.get('task_id') and row.get('run_id', '').startswith('work:'):
                    owner = db.execute('''SELECT t.status,i.status FROM work_tasks t LEFT JOIN items i ON i.item_id=t.item_id WHERE t.id=?''', (row['task_id'],)).fetchone()
                    if not owner or owner[0] == 'cancelled' or (owner[1] is not None and owner[1] != 'open'):
                        skipped = 'cancelled'
                if skipped:
                    db.execute('UPDATE message_deliveries SET status=?,updated_at=? WHERE id=?', (skipped, stamp, row['id']))
                    self.project_legacy(db, row, 'cancelled', stamp, skipped)
                    continue
                row['attempts'] += 1
                lease = (dt.datetime.fromisoformat(stamp) + dt.timedelta(minutes=5)).isoformat()
                db.execute("UPDATE message_deliveries SET status='sending',attempts=?,lease_until=?,updated_at=? WHERE id=?", (row['attempts'], lease, stamp, row['id']))
                db.execute("INSERT INTO delivery_attempts(id,delivery_id,number,status,started_at) VALUES(?,?,?,'sending',?)", (uuid.uuid4().hex, row['id'], row['attempts'], stamp))
                self.project_legacy(db, row, 'sending', stamp)
                return row
        return None

    def finish(self, row, status, error='', target=None, receipt=None):
        stamp = self.clock()
        retry = (dt.datetime.fromisoformat(stamp) + dt.timedelta(minutes=2)).isoformat()
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            current = db.execute('SELECT status,attempts FROM message_deliveries WHERE id=?', (row['id'],)).fetchone()
            if not current or current['attempts'] != row['attempts']:
                return
            if current['status'] != 'sending' and not (current['status'] == 'unknown' and status in ('sent','accepted')):
                return
            db.execute('''UPDATE message_deliveries SET status=?,error=?,target=COALESCE(?,target),receipt=COALESCE(?,receipt),
                lease_until=NULL,available_at=?,updated_at=? WHERE id=? ''', (status, error, target, receipt, retry, stamp, row['id']))
            db.execute('''UPDATE delivery_attempts SET status=?,finished_at=?,target=COALESCE(?,target),receipt=?,error=?
                WHERE delivery_id=? AND number=? AND status IN ('sending','unknown') ''', (status, stamp, target, receipt, error, row['id'], row['attempts']))
            self.project_legacy(db, row, status, stamp, error, target, receipt, retry)



def communications(store, clock, policy=None):
    from core.communication import CommunicationService
    return CommunicationService(SqliteMessages(store, clock), clock, policy)
