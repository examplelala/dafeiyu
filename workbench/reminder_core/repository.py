"""SQLite persistence and atomic queue operations; no model/network dependencies."""
from core.infrastructure.runtime_repository import SqliteRunRepository
import datetime as dt
import json
import uuid

from .settings import TZ, now, parse_time
from .schedules import parse_times, latest_slot, next_slot
from core.execution import ResultVerifier
from core.contracts import RunResult


def cancel_item_tasks(db, item_id, stamp):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='work_tasks'").fetchone():
        return
    db.execute("UPDATE work_tasks SET status='cancelled',version=version+1,updated_at=? "
               "WHERE item_id=? AND status IN ('pending','ready','running','retry','paused')", (stamp, item_id))
    db.execute("UPDATE work_notifications SET status='cancelled',updated_at=? WHERE task_id IN "
               "(SELECT id FROM work_tasks WHERE item_id=?) AND status IN ('pending','retry')", (stamp, item_id))
    db.execute("UPDATE message_deliveries SET status='cancelled',updated_at=? WHERE message_id IN (SELECT id FROM message_intents WHERE task_id IN (SELECT id FROM work_tasks WHERE item_id=?)) AND status IN ('pending','retry')", (stamp, item_id))
    db.execute("INSERT OR IGNORE INTO message_suppressions SELECT id,?,'事项已停止' FROM work_tasks WHERE item_id=?", (stamp, item_id))


def defer_item_tasks(db, item_id, stamp, not_before=None, reopen=False):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='work_tasks'").fetchone():
        return
    for row in db.execute("SELECT * FROM work_tasks WHERE item_id=? AND status IN ('pending','ready','running','retry','paused')", (item_id,)).fetchall():
        due = max(row["requested_for"], not_before or stamp)
        expiry = (parse_time(due) + dt.timedelta(hours=24)).isoformat(timespec="seconds")
        db.execute("UPDATE work_tasks SET status=?,execute_at=?,expires_at=?,version=version+1,updated_at=? WHERE id=?",
                   ("pending" if not_before or reopen else "paused", due, expiry, stamp, row["id"]))
    db.execute("UPDATE work_notifications SET status='cancelled',updated_at=? WHERE task_id IN "
               "(SELECT id FROM work_tasks WHERE item_id=?) AND status IN ('pending','retry')", (stamp, item_id))


class TaskRepository:
    def __init__(self, store):
        self.store = store
        with store.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS task_schedules (
                    id TEXT PRIMARY KEY,title TEXT NOT NULL,action TEXT NOT NULL,params TEXT NOT NULL,
                    next_at TEXT NOT NULL,daily_hour INTEGER NOT NULL,enabled INTEGER NOT NULL DEFAULT 1,
                    daily_times TEXT);
                CREATE TABLE IF NOT EXISTS work_tasks (
                    id TEXT PRIMARY KEY,request_key TEXT UNIQUE,request_hash TEXT NOT NULL,
                    title TEXT NOT NULL,action TEXT NOT NULL,params TEXT NOT NULL,
                    execute_at TEXT NOT NULL,requested_for TEXT NOT NULL,expires_at TEXT NOT NULL,
                    status TEXT NOT NULL,notify INTEGER NOT NULL,item_id TEXT REFERENCES items(item_id),
                    origin TEXT NOT NULL,max_attempts INTEGER NOT NULL,attempts INTEGER NOT NULL DEFAULT 0,
                    version INTEGER NOT NULL DEFAULT 1,lease_until TEXT,claim_token TEXT,
                    result TEXT NOT NULL DEFAULT '{}',error TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,updated_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS work_runs (
                    id TEXT PRIMARY KEY,task_id TEXT NOT NULL REFERENCES work_tasks(id),
                    claim_token TEXT NOT NULL,status TEXT NOT NULL,started_at TEXT NOT NULL,
                    finished_at TEXT,result TEXT NOT NULL DEFAULT '{}',error TEXT NOT NULL DEFAULT '',cost_usd REAL,
                    raw_output TEXT NOT NULL DEFAULT '');
                CREATE TABLE IF NOT EXISTS work_notifications (
                    id TEXT PRIMARY KEY,task_id TEXT NOT NULL REFERENCES work_tasks(id),
                    run_id TEXT REFERENCES work_runs(id),dedup_key TEXT UNIQUE NOT NULL,
                    text TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'pending',available_at TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,recipient TEXT,message_id TEXT,
                    lease_until TEXT,error TEXT NOT NULL DEFAULT '',created_at TEXT NOT NULL,updated_at TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS idx_work_due ON work_tasks(status,execute_at);
                CREATE INDEX IF NOT EXISTS idx_notifications_due ON work_notifications(status,available_at);
                CREATE TABLE IF NOT EXISTS mcd_deal_state (
                    config_key TEXT PRIMARY KEY, active TEXT NOT NULL, updated_at TEXT NOT NULL);
            """)
            columns = {r["name"] for r in db.execute("PRAGMA table_info(work_runs)")}
            if "raw_output" not in columns:
                db.execute("ALTER TABLE work_runs ADD COLUMN raw_output TEXT NOT NULL DEFAULT ''")
            schedule_columns = {r["name"] for r in db.execute("PRAGMA table_info(task_schedules)")}
            task_columns = {r['name'] for r in db.execute('PRAGMA table_info(work_tasks)')}
            for column in ('conversation_id', 'request_id', 'source', 'actor'):
                if column not in task_columns:
                    db.execute('ALTER TABLE work_tasks ADD COLUMN ' + column + " TEXT NOT NULL DEFAULT ''")
            if "daily_times" not in schedule_columns:
                db.execute("ALTER TABLE task_schedules ADD COLUMN daily_times TEXT")
            for row in db.execute("SELECT id,daily_hour,daily_times FROM task_schedules").fetchall():
                if not row["daily_times"]:
                    db.execute("UPDATE task_schedules SET daily_times=? WHERE id=?",
                               (json.dumps(["%02d:00" % int(row["daily_hour"])]), row["id"]))
            # 检查待办 used to need two switches (settings.enabled AND the schedule). Fold the
            # legacy setting into the schedule once, so the task row is the only switch.
            scan = db.execute("SELECT enabled FROM task_schedules WHERE id='nightly-scan'").fetchone()
            has_settings = db.execute("SELECT 1 FROM sqlite_master WHERE name='settings'").fetchone()
            legacy = db.execute("SELECT value FROM settings WHERE key='enabled'").fetchone() if has_settings else None
            if scan and legacy:
                if json.loads(legacy["value"]) is False:
                    db.execute("UPDATE task_schedules SET enabled=0 WHERE id='nightly-scan'")
                db.execute("DELETE FROM settings WHERE key='enabled'")
            db.execute("UPDATE task_schedules SET title='检查待办' WHERE id='nightly-scan' AND title='每日开放事项检查'")
            # Retire city-level IP location. Device fixes and finished runs are unaffected.
            db.execute("DELETE FROM task_schedules WHERE action='location'")
            db.execute("UPDATE work_tasks SET status='cancelled',version=version+1,updated_at=?,"
                       "error='城市级 IP 定位已移除' WHERE action='location' "
                       "AND status IN ('pending','ready','running','retry','paused')", (now(),))
            db.execute("DROP TABLE IF EXISTS user_area")
            # Historical records are indexed without publishing historical feedback.
            db.execute('''INSERT OR IGNORE INTO runtime_runs
                (id,backend,task_id,status,result,error,cost_usd,started_at,finished_at)
                SELECT 'work:'||r.id,t.action,r.task_id,r.status,r.result,r.error,r.cost_usd,r.started_at,r.finished_at
                FROM work_runs r JOIN work_tasks t ON t.id=r.task_id''')

    @staticmethod
    def decode(row):
        if row is None:
            return None
        row = dict(row)
        for key in ("params", "result"):
            if key in row:
                row[key] = json.loads(row[key])
        return row

    def get(self, task_id):
        with self.store.connect() as db:
            return self.decode(db.execute("SELECT * FROM work_tasks WHERE id=?", (task_id,)).fetchone())

    def find_open_task(self, item_id, action, day):
        """An unfinished task of the same kind for the same item on one day."""
        if not item_id:
            return None
        with self.store.connect() as db:
            row = db.execute("SELECT * FROM work_tasks WHERE item_id=? AND action=? "
                             "AND substr(execute_at,1,10)=? "
                             "AND status IN ('pending','ready','running','retry','paused')",
                             (item_id, action, day)).fetchone()
            return self.decode(row)

    def delete_task(self, task_id):
        """Remove a task and its records. Refuses while it is still running."""
        with self.store.connect() as db:
            row = db.execute("SELECT status FROM work_tasks WHERE id=?", (task_id,)).fetchone()
            if not row:
                return False
            if row["status"] == "running":
                raise ValueError("任务正在执行，请稍后再删除")
            db.execute("BEGIN IMMEDIATE")
            self._delete_runtime(db, [task_id])
            db.execute("DELETE FROM work_notifications WHERE task_id=?", (task_id,))
            db.execute("DELETE FROM execution_events WHERE run_key IN (SELECT 'work:'||id FROM work_runs WHERE task_id=?)", (task_id,))
            db.execute("DELETE FROM work_runs WHERE task_id=?", (task_id,))
            db.execute("DELETE FROM work_tasks WHERE id=?", (task_id,))
            return True

    def delete_schedule(self, schedule_id):
        """Remove a schedule and the tasks it generated that never finished."""
        with self.store.connect() as db:
            if not db.execute("SELECT 1 FROM task_schedules WHERE id=?", (schedule_id,)).fetchone():
                return False
            db.execute("BEGIN IMMEDIATE")
            pattern = schedule_id + ":%"
            ids = [r[0] for r in db.execute("SELECT id FROM work_tasks WHERE request_key LIKE ? AND origin='schedule'", (pattern,))]
            self._delete_runtime(db, ids)
            db.execute("DELETE FROM execution_events WHERE run_key IN (SELECT 'work:'||r.id FROM work_runs r JOIN work_tasks t ON t.id=r.task_id WHERE t.request_key LIKE ? AND t.origin='schedule')", (pattern,))
            db.execute("DELETE FROM work_notifications WHERE task_id IN "
                       "(SELECT id FROM work_tasks WHERE request_key LIKE ? AND origin='schedule')", (pattern,))
            db.execute("DELETE FROM work_runs WHERE task_id IN "
                       "(SELECT id FROM work_tasks WHERE request_key LIKE ? AND origin='schedule')", (pattern,))
            db.execute("DELETE FROM work_tasks WHERE request_key LIKE ? AND origin='schedule'", (pattern,))
            db.execute("DELETE FROM task_schedules WHERE id=?", (schedule_id,))
            return True

    @staticmethod
    def _delete_runtime(db, task_ids):
        for task_id in task_ids:
            db.execute('DELETE FROM result_events WHERE run_id IN (SELECT id FROM runtime_runs WHERE task_id=?)', (task_id,))
            db.execute('DELETE FROM message_intents WHERE task_id=?', (task_id,))
            db.execute('DELETE FROM runtime_runs WHERE task_id=?', (task_id,))
            db.execute('DELETE FROM message_suppressions WHERE task_id=?', (task_id,))

    def find_request(self, request_key):
        with self.store.connect() as db:
            return self.decode(db.execute("SELECT * FROM work_tasks WHERE request_key=?", (request_key,)).fetchone())

    def rows(self, table, limit=200):
        if table not in ("work_tasks", "work_runs", "work_notifications", "task_schedules"):
            raise ValueError("未知任务表")
        order = "next_at" if table == "task_schedules" else "started_at" if table == "work_runs" else "created_at"
        with self.store.connect() as db:
            rows = [self.decode(r) for r in db.execute(f"SELECT * FROM {table} ORDER BY {order} DESC LIMIT ?", (limit,))]
            for row in rows:
                row.pop("raw_output", None)
            return rows

    def insert(self, spec, fingerprint, origin, invocation=None):
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if spec["request_key"]:
                previous = db.execute("SELECT * FROM work_tasks WHERE request_key=?", (spec["request_key"],)).fetchone()
                if previous:
                    if previous["request_hash"] != fingerprint:
                        raise ValueError("同一请求键不能用于不同任务")
                    return self.decode(previous)
            if spec["item_id"]:
                item = db.execute("SELECT status FROM items WHERE item_id=?", (spec["item_id"],)).fetchone()
                if not item or item["status"] not in ("open", "deferred"):
                    raise ValueError("关联事项不存在、已完成或已取消")
            task_id, stamp = str(uuid.uuid4()), now()
            state = "ready" if spec["ready"] else "pending"
            db.execute("INSERT INTO work_tasks(id,request_key,request_hash,title,action,params,execute_at,requested_for,expires_at,status,notify,item_id,origin,max_attempts,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (task_id, spec["request_key"], fingerprint, spec["title"], spec["action"], json.dumps(spec["params"], ensure_ascii=False),
                        spec["execute_at"], spec["execute_at"], spec["expires_at"], state, spec["notify"], spec["item_id"], origin,
                        spec["max_attempts"], stamp, stamp))
            if invocation:
                db.execute('UPDATE work_tasks SET conversation_id=?,request_id=?,source=?,actor=? WHERE id=?',
                    (invocation.conversation_id, invocation.request_id, invocation.source, invocation.actor, task_id))
            return self.decode(db.execute("SELECT * FROM work_tasks WHERE id=?", (task_id,)).fetchone())

    def dispatch_due(self, stamp):
        """Only make eligible due work ready; never execute actions or send."""
        value = stamp.isoformat(timespec="seconds")
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            changed = db.execute("UPDATE work_tasks SET status='ready',updated_at=? WHERE status IN ('pending','retry') "
                                 "AND execute_at<=? AND (item_id IS NULL OR item_id IN (SELECT item_id FROM items WHERE status='open'))", (value, value))
            return changed.rowcount

    def seed_scan_schedule(self, stamp=None):
        stamp = stamp or dt.datetime.now(TZ)
        due = stamp.replace(hour=3, minute=0, second=0, microsecond=0)
        if due <= stamp:
            due += dt.timedelta(days=1)
        with self.store.connect() as db:
            db.execute("INSERT OR IGNORE INTO task_schedules(id,title,action,params,next_at,daily_hour,daily_times) VALUES('nightly-scan','检查待办','scan','{\"apply\":true}',?,3,?)",
                       (due.isoformat(timespec="seconds"), json.dumps(["03:00"])))

    def schedule_times(self, row):
        try:
            times = json.loads(row["daily_times"] or "[]")
        except Exception:
            times = []
        if not times:
            times = ["%02d:00" % int(row["daily_hour"])]
        try:
            return parse_times(times)
        except ValueError:
            return ["%02d:00" % int(row["daily_hour"])]

    def update_schedule_times(self, schedule_id, times, stamp=None, create=True):
        """Set check times; the scan plan may be recreated after it was deleted."""
        stamp = stamp or dt.datetime.now(TZ)
        times = parse_times(times)
        due = next_slot(stamp, times)
        with self.store.connect() as db:
            row = db.execute("SELECT * FROM task_schedules WHERE id=?", (schedule_id,)).fetchone()
            if row:
                db.execute("UPDATE task_schedules SET daily_times=?,daily_hour=?,next_at=? WHERE id=?",
                           (json.dumps(times), int(times[0][:2]), due.isoformat(timespec="seconds"), schedule_id))
            elif create:
                db.execute("INSERT INTO task_schedules(id,title,action,params,next_at,daily_hour,daily_times,enabled) "
                           "VALUES(?,?,?,?,?,?,?,1)",
                           (schedule_id, "检查待办", "scan", json.dumps({"apply": True}),
                            due.isoformat(timespec="seconds"), int(times[0][:2]), json.dumps(times)))
            else:
                raise ValueError("没有这个定时计划")
        return {"id": schedule_id, "times": times, "next_at": due.isoformat(timespec="seconds")}

    def create_daily_schedule(self, title, text, times, stamp=None):
        """Create a user-owned daily reminder plan materialized into notify tasks."""
        stamp = stamp or dt.datetime.now(TZ)
        if not isinstance(title, str) or not 1 <= len(title.strip()) <= 300:
            raise ValueError("计划标题应为 1–300 字")
        if not isinstance(text, str) or not 1 <= len(text.strip()) <= 6000:
            raise ValueError("提醒内容应为 1–6000 字")
        times = parse_times(times)
        schedule_id = "daily-" + uuid.uuid4().hex[:12]
        due = next_slot(stamp, times)
        with self.store.connect() as db:
            db.execute("INSERT INTO task_schedules(id,title,action,params,next_at,daily_hour,daily_times,enabled) "
                       "VALUES(?,?,?,?,?,?,?,1)",
                       (schedule_id, title.strip(), "notify", json.dumps({"text": text.strip()}, ensure_ascii=False),
                        due.isoformat(timespec="seconds"), int(times[0][:2]), json.dumps(times)))
        return {"id": schedule_id, "title": title.strip(), "times": times,
                "next_at": due.isoformat(timespec="seconds")}

    def create_mcd_schedule(self, config=None, times=('10:50',), stamp=None):
        """Install the one nearby-beef check idempotently, without resetting its state."""
        from mcd_check import validate_config
        explicit_config = config is not None
        config = validate_config(config)
        times = parse_times(times)
        stamp = stamp or dt.datetime.now(TZ)
        due = next_slot(stamp, times).isoformat(timespec='seconds')
        identity = 'mcd-nearby-beef'
        title = '麦当劳附近牛肉优惠（低于24元）'
        with self.store.connect() as db:
            db.execute('INSERT OR IGNORE INTO task_schedules '
                       '(id,title,action,params,next_at,daily_hour,daily_times,enabled) VALUES(?,?,?,?,?,?,?,1)',
                       (identity, title, 'mcd', json.dumps({'mcd': config}, ensure_ascii=False),
                        due, int(times[0][:2]), json.dumps(times)))
            row = db.execute('SELECT * FROM task_schedules WHERE id=?', (identity,)).fetchone()
            if row['action'] != 'mcd' or (explicit_config and json.loads(row['params']) != {'mcd': config}):
                raise ValueError('已有麦当劳计划使用不同配置，请先核对')
            return dict(row)

    def use_mcd_phone_location(self):
        from mcd_check import validate_config
        with self.store.connect() as db:
            row = db.execute("SELECT * FROM task_schedules WHERE id='mcd-nearby-beef' AND action='mcd'").fetchone()
            if row is None:
                raise ValueError('请先创建麦当劳检查计划')
            params = json.loads(row['params'])
            params['mcd'] = validate_config(params['mcd'] | {'location_mode': 'mobile'})
            db.execute('UPDATE task_schedules SET params=? WHERE id=?', (json.dumps(params), row['id']))
        return dict(row) | {'params': json.dumps(params)}

    def materialize_schedules(self, stamp):
        value = stamp.isoformat(timespec="seconds")
        count = 0
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            for row in db.execute("SELECT * FROM task_schedules WHERE enabled=1 AND next_at<=?", (value,)).fetchall():
                times = self.schedule_times(row)
                # Missed slots collapse into one check for the latest slot.
                latest = latest_slot(stamp, times)
                key = row["id"] + ":" + latest.isoformat()
                task_id = str(uuid.uuid4())
                max_attempts = 2 if row["action"] in ("query", "scan", "mcd") else 1
                notify = 1 if row["action"] in ("notify", "mcd") else 0
                db.execute("INSERT OR IGNORE INTO work_tasks(id,request_key,request_hash,title,action,params,execute_at,requested_for,expires_at,status,notify,origin,max_attempts,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,'pending',?,'schedule',?,?,?)",
                           (task_id, key, key, row["title"], row["action"], row["params"], value, latest.isoformat(),
                            (stamp + dt.timedelta(hours=24)).isoformat(), notify, max_attempts, value, value))
                due = next_slot(stamp, times)
                db.execute("UPDATE task_schedules SET next_at=? WHERE id=?", (due.isoformat(timespec="seconds"), row["id"]))
                count += 1
        return count

    def claim(self, stamp, task_id=None):
        self.recover_stale(stamp)
        value = stamp.isoformat(timespec="seconds")
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            # Queries are read-only. A lost worker may safely repeat collection;
            # an outbox is created only by the valid final claim token.
            query = ("SELECT * FROM work_tasks WHERE status='ready' AND "
                     "(item_id IS NULL OR item_id IN (SELECT item_id FROM items WHERE status='open')) ")
            if task_id:
                query += "AND id=? "
            query += "ORDER BY execute_at LIMIT 1"
            row = db.execute(query, (task_id,) if task_id else ()).fetchone()
            if not row:
                return None
            token, run_id = str(uuid.uuid4()), str(uuid.uuid4())
            lease = (stamp + dt.timedelta(minutes=45)).isoformat(timespec="seconds")
            db.execute("UPDATE work_tasks SET status='running',claim_token=?,lease_until=?,attempts=attempts+1,updated_at=? WHERE id=?", (token, lease, value, row["id"]))
            db.execute("INSERT INTO work_runs(id,task_id,claim_token,status,started_at) VALUES(?,?,?,'running',?)", (run_id, row["id"], token, value))
            SqliteRunRepository.begin_in(db, 'work:' + run_id, row['action'], row['id'], value, row['conversation_id'])
            SqliteRunRepository.attempt_in(db, 'work:' + run_id, 'work:' + run_id, row['action'], value)
            task = self.decode(db.execute("SELECT * FROM work_tasks WHERE id=?", (row["id"],)).fetchone())
            task["run_id"] = run_id
            return task

    def cancel(self, task_id, stamp):
        with self.store.connect() as db:
            db.execute("UPDATE work_tasks SET status='cancelled',version=version+1,updated_at=? WHERE id=? AND status IN ('pending','ready','retry','running','paused')", (stamp, task_id))
            db.execute("UPDATE work_notifications SET status='cancelled',updated_at=? WHERE task_id=? AND status IN ('pending','retry')", (stamp, task_id))
            db.execute("UPDATE message_deliveries SET status='cancelled',updated_at=? WHERE message_id IN (SELECT id FROM message_intents WHERE task_id=?) AND status IN ('pending','retry')", (stamp, task_id))
            db.execute("UPDATE runtime_runs SET cancel_requested_at=? WHERE task_id=? AND status='running'", (stamp, task_id))
            if db.execute('SELECT 1 FROM work_tasks WHERE id=?', (task_id,)).fetchone():
                db.execute("INSERT OR IGNORE INTO message_suppressions VALUES(?,?,'用户取消')", (task_id, stamp))
        return self.get(task_id)

    def has_ready(self):
        with self.store.connect() as db:
            return bool(db.execute("SELECT 1 FROM work_tasks WHERE status='ready' UNION ALL SELECT 1 FROM work_notifications WHERE status IN ('pending','retry') AND available_at<=? UNION ALL SELECT 1 FROM result_events WHERE processed_at IS NULL UNION ALL SELECT 1 FROM message_deliveries WHERE channel='feishu' AND status IN ('pending','retry') AND available_at<=? LIMIT 1", (now(), now())).fetchone())

    def recover_stale(self, stamp):
        value = stamp.isoformat(timespec="seconds")
        with self.store.connect() as db:
            for row in db.execute("SELECT r.id,t.status FROM work_runs r JOIN work_tasks t ON t.id=r.task_id WHERE r.status='running' AND t.lease_until<?", (value,)).fetchall():
                status = 'cancelled' if row['status'] == 'cancelled' else 'interrupted'
                SqliteRunRepository.finish_in(db, 'work:' + row['id'], RunResult(status, error='执行进程中断'), value)
                SqliteRunRepository.finish_attempt_in(db, 'work:' + row['id'], value, status, '执行进程中断')
            for row in db.execute("SELECT r.result FROM work_runs r JOIN work_tasks t ON r.task_id=t.id WHERE r.status='running' AND t.status='running' AND t.lease_until<?", (value,)).fetchall():
                legacy = json.loads(row["result"]).get("legacy_run_id")
                if legacy:
                    db.execute("UPDATE runs SET status='interrupted',finished_at=?,error='执行进程中断' WHERE id=? AND status='running'", (value, legacy))
            db.execute("UPDATE work_runs SET status='interrupted',finished_at=?,error='执行进程中断，等待安全重试' WHERE status='running' AND task_id IN (SELECT id FROM work_tasks WHERE status='running' AND lease_until<?)", (value, value))
            db.execute("UPDATE work_runs SET status='cancelled',finished_at=?,error='任务已取消' WHERE status='running' AND task_id IN (SELECT id FROM work_tasks WHERE status='cancelled' AND lease_until<?)", (value, value))
            db.execute("UPDATE work_tasks SET status='ready',claim_token=NULL,updated_at=? WHERE status='running' AND lease_until<?", (value, value))
            db.execute("UPDATE work_notifications SET status='unknown',error='发送进程中断，结果待核对',updated_at=? WHERE status='sending' AND lease_until<?", (value, value))

    def finish(self, task, result, status, text=None, retry_at=None, stamp=None):
        stamp = (stamp or dt.datetime.now(TZ)).isoformat(timespec="seconds")
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute("SELECT * FROM work_tasks WHERE id=?", (task["id"],)).fetchone()
            saved = db.execute('SELECT status FROM work_runs WHERE id=?', (task['run_id'],)).fetchone()
            if saved is None or saved[0] != 'running':
                note = db.execute('SELECT id FROM work_notifications WHERE run_id=?', (task['run_id'],)).fetchone()
                return {'status': saved[0] if saved else 'cancelled', 'notification_id': note[0] if note else None}
            valid = (current and current["status"] == "running" and current["claim_token"] == task["claim_token"]
                     and current["version"] == task["version"])
            if valid and current["item_id"]:
                item = db.execute("SELECT status FROM items WHERE item_id=?", (current["item_id"],)).fetchone()
                valid = bool(item and item["status"] == "open")
            recorded_status = status if valid else "cancelled"
            if valid and status == 'completed' and task['action'] == 'mcd' and result.payload.get('status') != 'skipped':
                from dataclasses import replace
                from mcd_check import notification, result_summary
                from mcd_check import state_key
                config_key = state_key(result.payload['config'])
                previous = db.execute('SELECT active FROM mcd_deal_state WHERE config_key=?', (config_key,)).fetchone()
                decided, active = notification(result.payload, json.loads(previous[0]) if previous else {})
                decided['summary'] = result_summary(decided)
                result = replace(result, payload=decided)
                # State and the result event share this transaction. Preview/manual
                # runs with notify=False must not consume tomorrow's notification.
                if task['notify']:
                    db.execute('INSERT INTO mcd_deal_state(config_key,active,updated_at) VALUES(?,?,?) '
                               'ON CONFLICT(config_key) DO UPDATE SET active=excluded.active,updated_at=excluded.updated_at',
                               (config_key, json.dumps(active, ensure_ascii=False), stamp))
            payload = json.dumps(result.payload, ensure_ascii=False)
            db.execute("UPDATE work_runs SET status=?,finished_at=?,result=?,error=?,cost_usd=?,raw_output=? WHERE id=?",
                       (recorded_status, stamp, payload, result.error, result.cost_usd, result.raw_output, task["run_id"]))
            key = 'work:' + task['run_id']
            # State, compatibility projection and reliable result event commit together.
            SqliteRunRepository.begin_in(db, key, task['action'], task['id'], stamp)
            facts = {'run_id': key, 'backend': task['action'], 'task': {k: task[k] for k in ('id','title','action','notify','expires_at','conversation_id')},
                     'status': recorded_status, 'result': result.payload, 'error': result.error}
            SqliteRunRepository.finish_in(db, key, RunResult(recorded_status, result.payload, result.error, result.cost_usd,
                ResultVerifier.classify(task['action'], recorded_status, result.payload)), stamp, facts)
            SqliteRunRepository.finish_attempt_in(db, key, stamp, recorded_status, result.error, result.cost_usd)
            if not valid:
                if current and current["status"] == "running" and current["claim_token"] == task["claim_token"]:
                    db.execute("UPDATE work_tasks SET status='cancelled',updated_at=? WHERE id=?", (stamp, task["id"]))
                return {"status": "cancelled", "notification_id": None}
            db.execute("UPDATE work_tasks SET status=?,result=?,error=?,execute_at=?,claim_token=NULL,lease_until=NULL,updated_at=? WHERE id=?",
                       (status, payload, result.error, retry_at or current["execute_at"], stamp, task["id"]))
            notification_id = None
            if text and status != "retry":
                key = str(uuid.uuid5(uuid.NAMESPACE_URL, "task-result:" + task["id"]))
                notification_id = str(uuid.uuid4())
                db.execute("INSERT OR IGNORE INTO work_notifications(id,task_id,run_id,dedup_key,text,available_at,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                           (notification_id, task["id"], task["run_id"], key, text, stamp, stamp, stamp))
            return {"status": status, "notification_id": notification_id}

    def claim_notification(self, stamp):
        value = stamp.isoformat(timespec="seconds")
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            # An interrupted send may already have reached Feishu. Keep it for
            # review rather than blindly sending it again after a long outage.
            db.execute("UPDATE work_notifications SET status='unknown',error='发送进程中断，结果待核对',updated_at=? WHERE status='sending' AND lease_until<?", (value, value))
            db.execute("UPDATE work_notifications SET status='cancelled',updated_at=? WHERE status IN ('pending','retry') AND task_id IN "
                       "(SELECT t.id FROM work_tasks t LEFT JOIN items i ON t.item_id=i.item_id WHERE t.status='cancelled' OR (t.item_id IS NOT NULL AND i.status!='open'))", (value,))
            row = db.execute("SELECT * FROM work_notifications WHERE status IN ('pending','retry') AND available_at<=? ORDER BY available_at LIMIT 1", (value,)).fetchone()
            if not row:
                return None
            db.execute("UPDATE work_notifications SET status='sending',attempts=attempts+1,lease_until=?,updated_at=? WHERE id=?",
                       ((stamp + dt.timedelta(minutes=5)).isoformat(), value, row["id"]))
            return dict(db.execute("SELECT * FROM work_notifications WHERE id=?", (row["id"],)).fetchone())

    def notification_state(self, row, status, error="", recipient=None, message_id=None, retry_at=None):
        with self.store.connect() as db:
            db.execute("UPDATE work_notifications SET status=?,error=?,recipient=COALESCE(?,recipient),message_id=COALESCE(?,message_id),available_at=COALESCE(?,available_at),lease_until=NULL,updated_at=? WHERE id=?",
                       (status, error, recipient, message_id, retry_at, now(), row["id"]))

    def pin_recipient(self, row, recipient):
        with self.store.connect() as db:
            db.execute("UPDATE work_notifications SET recipient=? WHERE id=? AND recipient IS NULL", (recipient, row["id"]))

    def counts(self):
        with self.store.connect() as db:
            return {"queued": db.execute("SELECT count(*) FROM work_tasks WHERE status IN ('pending','ready','retry','running')").fetchone()[0],
                    "notification_errors": db.execute("SELECT count(*) FROM work_notifications WHERE status IN ('retry','failed','unknown')").fetchone()[0]}

    def run_context(self, run_id, context):
        with self.store.connect() as db:
            db.execute("UPDATE work_runs SET result=? WHERE id=? AND status='running'", (json.dumps(context), run_id))
