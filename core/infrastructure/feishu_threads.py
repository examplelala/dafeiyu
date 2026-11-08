"""Durable routing for card replies, independent of the pet's native memory."""
from contextlib import closing, contextmanager
import datetime as dt
import hashlib
import json
from pathlib import Path
import sqlite3
import time


class FeishuThreads:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS card_routes (
                    message_id TEXT PRIMARY KEY, chat_id TEXT NOT NULL,
                    root_id TEXT NOT NULL, metadata TEXT NOT NULL, created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS card_replies (
                    message_id TEXT PRIMARY KEY, root_id TEXT NOT NULL,
                    text TEXT NOT NULL, created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS card_submissions (
                    message_id TEXT PRIMARY KEY, event_id TEXT NOT NULL UNIQUE,
                    inbox_id TEXT NOT NULL, text TEXT NOT NULL, created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS card_callback_checks (
                    message_id TEXT PRIMARY KEY, event_id TEXT NOT NULL UNIQUE,
                    state TEXT NOT NULL, error TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS progress_cards (
                    message_id TEXT PRIMARY KEY, run_key TEXT NOT NULL UNIQUE, chat_id TEXT NOT NULL,
                    title TEXT NOT NULL DEFAULT '', agent TEXT NOT NULL DEFAULT '小鱼',
                    state TEXT NOT NULL DEFAULT 'running', entries TEXT NOT NULL DEFAULT '[]',
                    truncated INTEGER NOT NULL DEFAULT 0, expanded INTEGER NOT NULL DEFAULT 0,
                    page INTEGER NOT NULL DEFAULT 0, started_at TEXT NOT NULL,
                    finished_at TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS idx_progress_cards_run ON progress_cards(run_key);
            ''')

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.path, timeout=15)) as db:
            db.row_factory = sqlite3.Row
            with db:
                yield db

    def register(self, message_id, chat_id, metadata, root_id=''):
        with self.connect() as db:
            db.execute('INSERT OR IGNORE INTO card_routes VALUES(?,?,?,?,?)',
                       (message_id, chat_id, root_id or message_id,
                        json.dumps(metadata, ensure_ascii=False), self.stamp()))

    def find(self, message_ids, chat_id):
        with self.connect() as db:
            for message_id in message_ids:
                if not isinstance(message_id, str) or not message_id:
                    continue
                row = db.execute('SELECT * FROM card_routes WHERE message_id=? AND chat_id=?',
                                 (message_id, chat_id)).fetchone()
                if row:
                    return dict(json.loads(row['metadata']), root_id=row['root_id'])
        return None

    def insert_progress(self, message_id, run_key, chat_id, title, agent, started_at):
        with self.connect() as db:
            db.execute('''INSERT OR IGNORE INTO progress_cards
                (message_id,run_key,chat_id,title,agent,started_at,updated_at)
                VALUES(?,?,?,?,?,?,?)''',
                (message_id, run_key, chat_id, title, agent, started_at, self.stamp()))

    def find_progress(self, message_id):
        with self.connect() as db:
            row = db.execute('SELECT * FROM progress_cards WHERE message_id=?', (message_id,)).fetchone()
        return dict(row) if row else None

    def find_progress_run(self, run_key):
        with self.connect() as db:
            row = db.execute('SELECT * FROM progress_cards WHERE run_key=?', (run_key,)).fetchone()
        return dict(row) if row else None

    def update_progress(self, message_id, **fields):
        allowed = {'title', 'agent', 'state', 'entries', 'truncated', 'expanded', 'page', 'finished_at'}
        updates = {key: value for key, value in fields.items() if key in allowed}
        if not updates:
            return
        updates['updated_at'] = self.stamp()
        assignments = ', '.join(key + '=?' for key in updates)
        with self.connect() as db:
            db.execute('UPDATE progress_cards SET ' + assignments + ' WHERE message_id=?',
                       (*updates.values(), message_id))

    @contextmanager
    def progress_lock(self, message_id, timeout=30):
        """Serialize card edits across the worker process and callback thread."""
        directory = self.path.parent / 'feishu-card-locks'
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / (hashlib.sha256(message_id.encode()).hexdigest()[:32] + '.lock')
        import os
        if os.name == 'nt':
            import msvcrt
            def acquire(file):
                file.seek(0)
                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            def release(file):
                file.seek(0)
                msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            def acquire(file):
                fcntl.flock(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            def release(file):
                fcntl.flock(file.fileno(), fcntl.LOCK_UN)
        with path.open('a+b') as file:
            if file.tell() == 0:
                file.write(b'0')
                file.flush()
            deadline = time.monotonic() + timeout
            while True:
                try:
                    acquire(file)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError('卡片更新繁忙') from None
                    time.sleep(0.05)
            try:
                yield
            finally:
                release(file)

    def save_reply(self, message_id, route, text):
        with self.connect() as db:
            db.execute('INSERT OR IGNORE INTO card_replies VALUES(?,?,?,?)',
                       (message_id, route['root_id'], text, self.stamp()))

    def submitted(self, message_id):
        with self.connect() as db:
            return db.execute('SELECT 1 FROM card_submissions WHERE message_id=?', (message_id,)).fetchone() is not None

    def claim_callback(self, message_id, event_id):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute('SELECT 1 FROM card_callback_checks WHERE event_id=?', (event_id,)).fetchone():
                return False
            row = db.execute('SELECT state FROM card_callback_checks WHERE message_id=?', (message_id,)).fetchone()
            if row and row['state'] != 'failed':
                return False
            db.execute('''INSERT INTO card_callback_checks VALUES(?,?,?, ?,?)
                ON CONFLICT(message_id) DO UPDATE SET event_id=excluded.event_id,
                state=excluded.state,error='',updated_at=excluded.updated_at''',
                (message_id, event_id, 'received', '', self.stamp()))
        return True

    def finish_callback(self, message_id, error=''):
        with self.connect() as db:
            db.execute('UPDATE card_callback_checks SET state=?,error=?,updated_at=? WHERE message_id=?',
                       ('failed' if error else 'verified', error, self.stamp(), message_id))

    def verified_callbacks(self):
        with self.connect() as db:
            return db.execute("SELECT count(*) FROM card_callback_checks WHERE state='verified'").fetchone()[0]

    @staticmethod
    def stamp():
        return dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).isoformat(timespec='seconds')
