"""Durable message events from cc-connect's local journal to authenticated SSE.

Only completed message writes/card replacements are mirrored. The journal is
shared by Windows and WSL; no bridge token or second Feishu listener is needed.
"""
import json
import logging
from pathlib import Path
import sqlite3
import threading
import time

from . import agent_cards, agent_chat

LOG = logging.getLogger(__name__)
MAX_LINE = 1024 * 1024


class AgentEvents:
    def __init__(self, directory, database):
        self.directory = Path(directory)
        Path(database).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(database, check_same_thread=False)
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.executescript('''
            CREATE TABLE IF NOT EXISTS events (
                seq INTEGER PRIMARY KEY AUTOINCREMENT, event_key TEXT UNIQUE,
                agent TEXT NOT NULL, payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS messages (
                agent TEXT NOT NULL, id TEXT NOT NULL, seq INTEGER NOT NULL,
                payload TEXT NOT NULL, seen REAL NOT NULL, PRIMARY KEY(agent,id));
            CREATE TABLE IF NOT EXISTS cursors (name TEXT PRIMARY KEY, offset INTEGER NOT NULL);
        ''')
        self.changed = threading.Condition(threading.RLock())
        self.stopped = threading.Event()
        self.thread = None
        self.chat_refresh_at = 0
        self.chats = {info['chat_id']: key for key, info in agent_chat.configured_agents().items() if info['chat_id']}

    def start(self):
        with self.changed:
            if self.thread is None:
                self.scan()
                self.thread = threading.Thread(target=self._watch, daemon=True, name='agent-events')
                self.thread.start()
        return self

    def _watch(self):
        while not self.stopped.wait(.2):
            try:
                self.scan()
            except (OSError, sqlite3.Error):
                LOG.exception('Agent message journal could not be read')

    def scan(self):
        with self.changed:
            if time.monotonic() >= self.chat_refresh_at:
                self.chats = {info['chat_id']: key for key, info in agent_chat.configured_agents().items() if info['chat_id']}
                self.chat_refresh_at = time.monotonic() + 3
            dirty = False
            with self.db:
                for path in sorted(self.directory.glob('*.jsonl')):
                    saved = self.db.execute('SELECT offset FROM cursors WHERE name=?', (path.name,)).fetchone()
                    offset = saved[0] if saved else 0
                    try:
                        size = path.stat().st_size
                        if size == offset:
                            continue
                        if size < offset:
                            offset = 0
                        with path.open('rb') as source:
                            source.seek(offset)
                            # Bound a pass, so one busy source cannot starve readers.
                            for _ in range(200):
                                line = source.readline(MAX_LINE + 1)
                                if len(line) > MAX_LINE:
                                    while line and not line.endswith(b'\n'):
                                        line = source.readline(MAX_LINE + 1)
                                    offset = source.tell()
                                    continue
                                if not line or not line.endswith(b'\n'):
                                    break  # writer may still be appending this record
                                offset = source.tell()
                                try:
                                    dirty = self._ingest(json.loads(line)) or dirty
                                except (ValueError, TypeError, KeyError, AttributeError):
                                    LOG.warning('Invalid agent message event skipped')
                        self.db.execute('INSERT OR REPLACE INTO cursors VALUES (?,?)', (path.name, offset))
                    except FileNotFoundError:
                        continue  # source rotated the completed segment
                if dirty:
                    self.db.execute('DELETE FROM events WHERE seq < (SELECT COALESCE(MAX(seq),0)-4000 FROM events)')
                    self.db.execute('DELETE FROM messages WHERE seen < ?', (time.time() - 86400 * 7,))
            if dirty:
                self.changed.notify_all()

    def _ingest(self, record):
        if not isinstance(record, dict):
            return False
        agent = self.chats.get(record.get('chat_id'))
        raw = record.get('message')
        if not agent or not isinstance(raw, dict) or not raw.get('message_id'):
            return
        key = record.get('event_id')
        if not isinstance(key, str) or not key:
            return
        if record.get('deleted'):
            payload = {'deleted': str(raw['message_id'])}
        else:
            row = agent_cards.normalize_message(raw)
            if not row:
                return
            payload = {'message': row}
        encoded = json.dumps(payload, ensure_ascii=False, separators=(',', ':'))
        cursor = self.db.execute('INSERT OR IGNORE INTO events(event_key,agent,payload) VALUES (?,?,?)',
                                 (key, agent, encoded))
        if not cursor.rowcount:
            return
        self.db.execute('INSERT OR REPLACE INTO messages VALUES (?,?,?,?,?)',
                        (agent, str(raw['message_id']), cursor.lastrowid, encoded, time.time()))
        with agent_chat._lock:
            agent_chat._cache.pop(agent, None)
        return True

    def snapshot(self, agent, history=()):
        """Merge a history response with recent source events under one cursor.

        History is a recovery source. Recent event bodies win even when Feishu's
        history API has not caught up with a successful card update yet.
        """
        with self.changed:
            cursor = self.db.execute('SELECT COALESCE(MAX(seq),0) FROM events').fetchone()[0]
            rows = {row['id']: row for row in history}
            deleted = []
            for identity, encoded in self.db.execute(
                    'SELECT id,payload FROM messages WHERE agent=? AND seen>? ORDER BY seq',
                    (agent, time.time() - 600)):
                payload = json.loads(encoded)
                if 'deleted' in payload:
                    rows.pop(identity, None)
                    deleted.append(identity)
                else:
                    rows[identity] = payload['message']
            ordered = sorted(rows.values(), key=lambda row: row.get('created_ms', 0))
            return {'messages': ordered[-50:], 'deleted': deleted, 'cursor': cursor}

    def read(self, agent, after):
        with self.changed:
            if self.stopped.is_set():
                return []
            low, high = self.db.execute('SELECT MIN(seq),COALESCE(MAX(seq),0) FROM events').fetchone()
            if after is None or after > high or (low is not None and after < low - 1):
                return [('reset', high, self.snapshot(agent))]
            return [('message', seq, json.loads(payload)) for seq, payload in self.db.execute(
                'SELECT seq,payload FROM events WHERE agent=? AND seq>? ORDER BY seq LIMIT 200', (agent, after))]

    def close(self):
        self.stopped.set()
        with self.changed:
            self.changed.notify_all()
        if self.thread:
            self.thread.join(2)
        with self.changed:
            self.db.close()


def stream(handler, agent, feed):
    """Flush each SSE frame as it arrives, retaining auth and host checks."""
    value = handler.headers.get('Last-Event-ID')
    try:
        after = int(value) if value else None
        if after is not None and after < 0:
            raise ValueError()
    except ValueError:
        after = None
    handler.send_response(200)
    handler.send_header('Content-Type', 'text/event-stream; charset=utf-8')
    handler.send_header('Cache-Control', 'no-cache, no-store, no-transform')
    handler.send_header('X-Accel-Buffering', 'no')
    handler.send_header('X-Content-Type-Options', 'nosniff')
    handler.send_header('Connection', 'close')
    handler.end_headers()
    handler.close_connection = True
    last_heartbeat = 0
    try:
        handler.wfile.write(b'retry: 1500\n\n')
        handler.wfile.flush()
        while not feed.stopped.is_set():
            # Logout/password changes must also invalidate an existing stream.
            if not handler.authenticated():
                break
            events = feed.read(agent, after)
            for kind, seq, payload in events:
                frame = f'id: {seq}\nevent: {kind}\ndata: {json.dumps(payload, ensure_ascii=False, separators=(",", ":"))}\n\n'
                handler.wfile.write(frame.encode('utf-8'))
                handler.wfile.flush()
                after = seq
            now = time.monotonic()
            if now - last_heartbeat >= 10:
                handler.wfile.write(b': heartbeat\n\n')
                handler.wfile.flush()
                last_heartbeat = now
            with feed.changed:
                if not feed.stopped.is_set():
                    feed.changed.wait(.5)
    except (BrokenPipeError, ConnectionResetError, TimeoutError, OSError):
        pass  # EventSource reconnects using Last-Event-ID.
