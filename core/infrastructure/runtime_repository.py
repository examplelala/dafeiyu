"""Transactional execution state/attempt repository. No model or transport IO."""
import json
import uuid

class SqliteRunRepository:
    """One state writer; callers may supply their transaction for atomic legacy projections."""
    def __init__(self, store, clock):
        self.store, self.clock = store, clock

    @staticmethod
    def begin_in(db, key, backend, task_id, stamp, conversation_id=''):
        db.execute('''INSERT OR IGNORE INTO runtime_runs
            (id,backend,task_id,status,started_at,conversation_id) VALUES(?,?,?,'running',?,?)''',
            (key, backend, task_id, stamp, conversation_id))

    @staticmethod
    def finish_in(db, key, result, stamp, feedback=None):
        row = db.execute('SELECT status,backend,task_id FROM runtime_runs WHERE id=?', (key,)).fetchone()
        if not row:
            raise ValueError('执行尚未登记：' + key)
        # A repeated producer cannot change a committed result or publish a second event.
        if row[0] != 'running':
            return False
        db.execute('''UPDATE runtime_runs SET status=?,result=?,error=?,cost_usd=?,verification=?,finished_at=?
            WHERE id=? AND status='running' ''',
            (result.status, json.dumps(result.payload, ensure_ascii=False), result.error,
             result.cost_usd, result.verification, stamp, key))
        facts = feedback if feedback is not None else {'run_id': key, 'status': result.status,
            'backend': row[1], 'task': {'id': row[2], 'title': row[2], 'notify': False}, 'result': result.payload, 'error': result.error}
        db.execute('INSERT OR IGNORE INTO result_events(id,run_id,payload,created_at) VALUES(?,?,?,?)',
                   (key + ':result', key, json.dumps(facts, ensure_ascii=False), stamp))
        return True

    @staticmethod
    def attempt_in(db, key, run_id, backend, stamp, model=None):
        db.execute('''INSERT OR IGNORE INTO runtime_attempts(id,run_id,backend,model,status,started_at)
            VALUES(?,?,?,?,'running',?)''', (key, run_id, backend, model, stamp))

    @staticmethod
    def finish_attempt_in(db, key, stamp, status, error='', cost=None, log_path=''):
        db.execute('''UPDATE runtime_attempts SET status=?,finished_at=?,error=?,cost_usd=?,log_path=?
            WHERE id=? AND status='running' ''', (status, stamp, error, cost, log_path, key))

    def get(self, key):
        with self.store.connect() as db:
            row = db.execute('SELECT * FROM runtime_runs WHERE id=?', (key,)).fetchone()
            if not row:
                return None
            result = dict(row)
            result['result'] = json.loads(result['result'])
            result['attempts'] = [dict(r) for r in db.execute('SELECT * FROM runtime_attempts WHERE run_id=? ORDER BY started_at,id', (key,))]
            result['verifications'] = [dict(r) for r in db.execute('SELECT * FROM runtime_verifications WHERE run_id=? ORDER BY created_at,rowid', (key,))]
            return result

    def verify(self, key, accepted, evidence, context):
        status, stamp = 'accepted' if accepted else 'rejected', self.clock()
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('INSERT INTO runtime_verifications(id,run_id,status,evidence,actor,source,created_at) VALUES(?,?,?,?,?,?,?)',
                (uuid.uuid4().hex, key, status, evidence, context.actor, context.source, stamp))
            db.execute('UPDATE runtime_runs SET verification=? WHERE id=?', (status, key))
        return self.get(key)

    def request_cancel(self, key):
        with self.store.connect() as db:
            db.execute('UPDATE runtime_runs SET cancel_requested_at=? WHERE id=? AND status=\'running\'', (self.clock(), key))



def runtime(store, clock):
    from core.execution import RunService
    return RunService(SqliteRunRepository(store, clock), clock)
