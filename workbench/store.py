"""Shared SQLite state for the scheduled runner and local web console."""
from __future__ import annotations

import contextlib
import datetime as dt
import json
import os
from pathlib import Path
import re
import sqlite3
import uuid

from reminder_core.settings import BASE, TZ, DEFAULTS, now, parse_time, validate_settings

SCAN_SCHEDULE = "nightly-scan"


class Store:
    def __init__(self, path=None):
        self.path = Path(path or os.environ.get("REMINDER_DB", BASE / "reminder.sqlite3"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY, mode TEXT NOT NULL, status TEXT NOT NULL,
                    started_at TEXT NOT NULL, finished_at TEXT, model TEXT,
                    settings TEXT NOT NULL DEFAULT '{}', sources TEXT NOT NULL DEFAULT '{}',
                    result TEXT NOT NULL DEFAULT '{}', error TEXT NOT NULL DEFAULT '',
                    cost_usd REAL, raw_output TEXT NOT NULL DEFAULT '');
                CREATE TABLE IF NOT EXISTS items (
                    item_id TEXT PRIMARY KEY, title TEXT NOT NULL, why_now TEXT NOT NULL DEFAULT '',
                    source TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'open',
                    deadline TEXT, notify_at TEXT, created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL, last_run_id TEXT REFERENCES runs(id));
                CREATE TABLE IF NOT EXISTS reminders (
                    id TEXT PRIMARY KEY, item_id TEXT NOT NULL REFERENCES items(item_id),
                    run_id TEXT REFERENCES runs(id), idempotency_key TEXT UNIQUE NOT NULL,
                    title TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
                    notify_at TEXT NOT NULL, created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL, status TEXT NOT NULL,
                    resource_type TEXT NOT NULL DEFAULT 'calendar', resource_id TEXT,
                    url TEXT, error TEXT NOT NULL DEFAULT '');
                CREATE INDEX IF NOT EXISTS idx_runs_started ON runs(started_at);
                CREATE INDEX IF NOT EXISTS idx_reminders_item ON reminders(item_id, status);
                CREATE INDEX IF NOT EXISTS idx_reminders_notify ON reminders(notify_at);
                CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS progress_events (
                    id TEXT PRIMARY KEY, request_key TEXT UNIQUE NOT NULL,
                    item_id TEXT NOT NULL REFERENCES items(item_id), action TEXT NOT NULL,
                    old_status TEXT NOT NULL, new_status TEXT NOT NULL,
                    evidence TEXT NOT NULL, source TEXT NOT NULL, origin TEXT NOT NULL,
                    observed_at TEXT NOT NULL, created_at TEXT NOT NULL, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS reminder_jobs (
                    id TEXT PRIMARY KEY, event_id TEXT NOT NULL REFERENCES progress_events(id),
                    item_id TEXT NOT NULL REFERENCES items(item_id),
                    reminder_id TEXT NOT NULL REFERENCES reminders(id), operation TEXT NOT NULL,
                    target_at TEXT, status TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0,
                    retry_at TEXT, last_error TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL, UNIQUE(event_id,reminder_id));
                CREATE INDEX IF NOT EXISTS idx_jobs_pending ON reminder_jobs(status,retry_at);
            """)
            columns = {r[1] for r in db.execute("PRAGMA table_info(items)")}
            for column, kind in {"progress_at": "TEXT", "progress_origin": "TEXT",
                                 "progress_note": "TEXT", "not_before": "TEXT",
                                 "last_progress_event": "TEXT"}.items():
                if column not in columns:
                    db.execute(f"ALTER TABLE items ADD COLUMN {column} {kind}")
            from reminder_core.execution.events import init_schema
            init_schema(db)
            from core.infrastructure.schema import initialize
            initialize(db)

    @contextlib.contextmanager
    def connect(self):
        db = sqlite3.connect(str(self.path), timeout=15)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=15000")
        # Use SQLite's default rollback journal: the same file is used by Windows
        # and WSL on a mounted drive; no shared-memory WAL assumption is needed.
        try:
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def _scan_schedule(db):
        # The 检查待办 schedule row owns the on/off switch; settings only mirror it.
        try:
            return db.execute("SELECT enabled,daily_hour,daily_times FROM task_schedules WHERE id=?",
                              (SCAN_SCHEDULE,)).fetchone()
        except sqlite3.OperationalError:
            return None

    def settings(self):
        with self.connect() as db:
            saved = {r["key"]: json.loads(r["value"]) for r in db.execute("SELECT * FROM settings")}
            schedule = self._scan_schedule(db)
        result = DEFAULTS | saved
        if schedule is not None:
            result["enabled"] = bool(schedule["enabled"])
        return result

    def save_settings(self, values):
        merged = self.settings() | values
        validate_settings(merged)
        with self.connect() as db:
            schedule = self._scan_schedule(db)
            if schedule is not None and "enabled" in values and bool(schedule["enabled"]) != values["enabled"]:
                if values["enabled"]:
                    from reminder_core.schedules import next_slot, parse_times
                    try:
                        times = parse_times(json.loads(schedule["daily_times"] or "[]"))
                    except ValueError:
                        times = ["%02d:00" % int(schedule["daily_hour"])]
                    due = next_slot(dt.datetime.now(TZ), times).isoformat(timespec="seconds")
                    db.execute("UPDATE task_schedules SET enabled=1,next_at=? WHERE id=?", (due, SCAN_SCHEDULE))
                else:
                    db.execute("UPDATE task_schedules SET enabled=0 WHERE id=?", (SCAN_SCHEDULE,))
            for key, value in merged.items():
                if key == "enabled" and schedule is not None:
                    continue
                db.execute("INSERT INTO settings VALUES (?,?,?) ON CONFLICT(key) DO UPDATE SET "
                           "value=excluded.value, updated_at=excluded.updated_at",
                           (key, json.dumps(value, ensure_ascii=False), now()))
        return merged

    def start_run(self, mode, config, trigger="manual"):
        run_id = str(uuid.uuid4())
        with self.connect() as db:
            db.execute("INSERT INTO runs(id,mode,status,started_at,model,settings,result) "
                       "VALUES(?,?,'running',?,?,?,?)",
                       (run_id, mode, now(), config["model"], json.dumps(config),
                        json.dumps({"trigger": trigger})))
        return run_id

    def finish_run(self, run_id, status, result, sources, error="", cost=None, raw=""):
        with self.connect() as db:
            db.execute("UPDATE runs SET status=?,finished_at=?,result=?,sources=?,error=?,"
                       "cost_usd=?,raw_output=? WHERE id=?",
                       (status, now(), json.dumps(result, ensure_ascii=False),
                        json.dumps(sources, ensure_ascii=False), error, cost, raw, run_id))

    def recover_runs(self):
        # Call only while holding the exclusive execution lock. Then any old
        # running row belongs to an interrupted process, never a live job.
        with self.connect() as db:
            db.execute("UPDATE runs SET status='interrupted',finished_at=?,error=? WHERE status='running'",
                       (now(), "上轮进程中断；已释放执行锁，可重新检查"))

    def upsert_item(self, item, run_id=None):
        stamp = now()
        with self.connect() as db:
            existing = db.execute("SELECT * FROM items WHERE item_id=?", (item["item_id"],)).fetchone()
            if existing and existing["status"] != "open":
                return False
            if existing and existing["not_before"] and parse_time(existing["not_before"]) > dt.datetime.now(TZ):
                return False
            # Preserve explicitly adjusted dates against a model's older snapshot.
            if existing and existing["progress_origin"] in ("skill", "web", "manual"):
                item = dict(item)
                for key in ("deadline", "notify_at"):
                    if existing[key] is not None:
                        item[key] = existing[key]
            db.execute("INSERT INTO items(item_id,title,why_now,source,deadline,notify_at,created_at,"
                       "updated_at,last_run_id) VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(item_id) DO UPDATE SET "
                       "title=excluded.title,why_now=excluded.why_now,source=excluded.source,"
                       "deadline=excluded.deadline,notify_at=excluded.notify_at,updated_at=excluded.updated_at,"
                       "last_run_id=excluded.last_run_id",
                       (item["item_id"], item["title"], item.get("why_now", ""), item.get("source", ""),
                        item.get("deadline"), item.get("notify_at"), stamp, stamp, run_id))
        return True

    def list_rows(self, table, limit=200):
        order = {"runs": "started_at", "items": "updated_at", "reminders": "notify_at",
                 "progress_events": "created_at", "reminder_jobs": "created_at"}
        if table not in order:
            raise ValueError("未知数据表")
        with self.connect() as db:
            rows = [dict(r) for r in db.execute(
                f"SELECT * FROM {table} ORDER BY {order[table]} DESC LIMIT ?", (limit,))]
        if table == "runs":
            for row in rows:
                for key in ("settings", "sources", "result"):
                    row[key] = json.loads(row[key])
                row.pop("raw_output", None)
        return rows

    def run_detail(self, run_id):
        with self.connect() as db:
            row = db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        if not row:
            return None
        row = dict(row)
        for key in ("settings", "sources", "result"):
            row[key] = json.loads(row[key])
        return row

    def summary(self):
        with self.connect() as db:
            count = lambda q, args=(): db.execute(q, args).fetchone()[0]
            return {
                "open_items": count("SELECT count(*) FROM items WHERE status='open'"),
                "upcoming": count("SELECT count(*) FROM reminders WHERE status IN ('scheduled','legacy') AND notify_at>=?", (now(),)),
                "failed_reminders": count("SELECT count(*) FROM reminders WHERE status IN ('failed','uncertain','creating')"),
                "runs": count("SELECT count(*) FROM runs"),
                "pending_sync": count("SELECT count(*) FROM reminder_jobs WHERE status IN ('pending','blocked')"),
            }

    def release_deferrals(self, stamp=None):
        stamp = stamp or dt.datetime.now(TZ)
        with self.connect() as db:
            db.execute("UPDATE items SET status='open',updated_at=? WHERE status='deferred' "
                       "AND not_before IS NOT NULL AND not_before<=?", (now(), stamp.isoformat(timespec="seconds")))

    def import_legacy(self, base):
        """Import JSONL once, without claiming a new notification was created."""
        base = Path(base)
        with self.connect() as db:
            if db.execute("SELECT 1 FROM meta WHERE key='legacy_import_v1'").fetchone():
                return
            path = base / "sent.jsonl"
            if path.exists():
                for line in path.read_text(encoding="utf-8-sig").splitlines():
                    if not line.strip():
                        continue
                    entry = json.loads(line)
                    item_id = entry["item_id"]
                    stamp = entry.get("created_at") or now()
                    due = parse_time(entry["due"]).isoformat(timespec="seconds")
                    resource_id = entry.get("event_id") or entry.get("guid")
                    resource_type = "calendar" if entry.get("event_id") else "task"
                    url = ("https://applink.feishu.cn/client/todo/detail?guid=" + resource_id
                           if resource_id and resource_type == "task" else None)
                    db.execute("INSERT OR IGNORE INTO items(item_id,title,source,created_at,updated_at,notify_at) "
                               "VALUES(?,?,?,?,?,?)", (item_id, item_id, "历史 sent.jsonl", stamp, stamp, due))
                    db.execute("INSERT OR IGNORE INTO reminders(id,item_id,idempotency_key,title,notify_at,"
                               "created_at,updated_at,status,resource_type,resource_id,url) VALUES(?,?,?,?,?,?,?,'legacy',?,?,?)",
                               (str(uuid.uuid4()), item_id, "legacy:" + str(resource_id or item_id),
                                item_id, due, stamp, stamp, resource_type, resource_id, url))
            db.execute("INSERT INTO meta VALUES('legacy_import_v1',?)", (now(),))

    def enrich_legacy_titles(self, snapshot):
        """Fill imported titles using actual captured Feishu task metadata."""
        section = snapshot.split("## tasks\n", 1)
        if len(section) != 2:
            return
        section = section[1].split("\n\n## ", 1)[0]
        with self.connect() as db:
            for line in section.splitlines():
                match = re.match(r"^- (.*?) \| guid=([a-zA-Z0-9-]+) \| due=.*? \| (.*)$", line)
                if not match:
                    continue
                title, guid, description = match.groups()
                rows = db.execute("SELECT item_id FROM reminders WHERE resource_type='task' AND resource_id=? AND status='legacy'", (guid,)).fetchall()
                for row in rows:
                    db.execute("UPDATE reminders SET title=?,description=? WHERE resource_id=? AND title=item_id",
                               (title, description, guid))
                    db.execute("UPDATE items SET title=?,why_now=?,source='飞书任务（历史提醒）' WHERE item_id=? AND title=item_id",
                               (title, description, row["item_id"]))


@contextlib.contextmanager
def execution_lock(base=BASE):
    """OS-held lock. Closing/killing the process releases it; no stale marker."""
    path = Path(base) / "runner.lock"
    fh = path.open("a+b")
    try:
        if os.name == "nt":
            import msvcrt
            # Windows permits locking past EOF. Do not read the lock byte:
            # another owner may hold it, causing the read itself to fail.
            fh.seek(0)
            try:
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                raise RuntimeError("已有一轮检查正在执行") from None
        else:
            import fcntl
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RuntimeError("已有一轮检查正在执行") from None
        yield
    finally:
        fh.close()
