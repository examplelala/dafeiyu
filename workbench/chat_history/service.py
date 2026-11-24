"""Two transcript modules over a rebuildable, incremental SQLite read index.

Native stores are only opened for reading. The cache never becomes a task or
conversation owner, and no public API accepts a filesystem path.
"""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import sqlite3
import threading
import time

from .parsers import clean, iso, parse_claude, parse_codex, parse_fish
from .sources import bridge_roles, codex_titles, discover

MAX_LINE = 64 * 1024 * 1024


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def project(cwd):
    if not cwd:
        return '未记录项目'
    path = PureWindowsPath(cwd) if '\\' in cwd else Path(cwd)
    for index, part in enumerate(path.parts[:-1]):
        if part in ('.claude', '.codex') and path.parts[index + 1] == 'worktrees' and index:
            return path.parts[index - 1]
    return path.name or cwd


class HistoryService:
    def __init__(self, base, sources=None, clock=time.time, source_loader=None):
        self.base, self.clock = Path(base), clock
        self.path = self.base / 'chat-history.sqlite3'
        self.sources = sources
        self.source_loader = source_loader
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.worker = None
        self.scanning = False
        self.last_scan = 0
        self.error = ''
        self.scan_deadline = None
        self.source_status = []
        self.base.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS history_files(
                    id TEXT PRIMARY KEY, source_id TEXT NOT NULL, module TEXT NOT NULL,
                    path TEXT NOT NULL, logical_id TEXT NOT NULL, metadata TEXT NOT NULL,
                    signature TEXT NOT NULL, offset INTEGER NOT NULL, head TEXT NOT NULL,
                    inode TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS history_messages(
                    file_id TEXT NOT NULL REFERENCES history_files(id) ON DELETE CASCADE,
                    event_id TEXT NOT NULL, position INTEGER NOT NULL,
                    role TEXT NOT NULL, kind TEXT NOT NULL, text TEXT NOT NULL,
                    stamp REAL NOT NULL, name TEXT NOT NULL,
                    PRIMARY KEY(file_id,event_id));
                CREATE INDEX IF NOT EXISTS history_logical ON history_files(module,logical_id);
                CREATE INDEX IF NOT EXISTS history_message_file ON history_messages(file_id,stamp,position);
                CREATE INDEX IF NOT EXISTS history_message_window ON history_messages(kind,stamp);
            ''')

    def connect(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        return closing(db)

    def close(self):
        self.stop.set()

    def native_names(self, module, native_ids):
        """Resolve only the requested native IDs using the existing read index.

        A background refresh discovers newly generated titles; the request never
        scans transcripts or invokes a model. Native titles beat prompt fallbacks.
        """
        self._validate(module, 1, 0)
        identities = {digest(module + ':' + str(identity)): str(identity) for identity in native_ids if identity}
        if not identities:
            return {}
        self.request_refresh()
        names = {}
        keys = list(identities)
        with self.connect() as db:
            for start in range(0, len(keys), 300):
                batch = keys[start:start + 300]
                placeholders = ','.join('?' for _ in batch)
                records = db.execute('SELECT logical_id,metadata FROM history_files WHERE module=? AND logical_id IN (' + placeholders + ')',
                                     [module, *batch])
                for record in records:
                    meta = json.loads(record['metadata'])
                    identity = identities[record['logical_id']]
                    source = 'title' if meta.get('title') else 'first_message'
                    name = ' '.join(clean(meta.get('title') or meta.get('first_user') or '').split())[:180]
                    if name and (identity not in names or source == 'title'):
                        names[identity] = {'name': name, 'source': source}
        return names

    def recent(self, module, hours=48, max_chars=14000, until=None, source_ids=None, path_filter=None):
        from .recent import recent
        return recent(self,module,hours,max_chars,until,source_ids,path_filter)

    def request_refresh(self, force=False):
        with self.lock:
            if self.scanning or self.stop.is_set() or (not force and self.last_scan and self.clock() - self.last_scan < 30):
                return
            self.scanning = True
            self.worker = threading.Thread(target=self._run_scan, daemon=True, name='chat-history-index')
            self.worker.start()

    def _run_scan(self):
        try:
            self.refresh()
        except Exception as exc:
            self.error = '记录整理未完成：' + str(exc)[:240]
        finally:
            with self.lock:
                self.scanning = False

    def status(self, module):
        return {'indexing': self.scanning, 'updated_at': iso(self.last_scan), 'error': self.error,
                'sources': [s for s in self.source_status if s['module'] == module],
                'coverage_note': '仅整理已列出的本机会话文件；Claude 普通 Chat 与未接入的云端聊天不在本次范围内。'}

    def refresh(self, sources=None, prune=True, deadline=None, path_filter=None):
        """Synchronous entry for tests/maintenance; the HTTP consumer uses a thread."""
        self.scan_deadline = deadline
        sources = sources if sources is not None else self.source_loader() if self.source_loader else self.sources if self.sources is not None else discover(self.base)
        roles = bridge_roles(sources)
        source_ids = {s.id for s in sources}
        if prune:
            with self.connect() as db, db:
                old_sources = {r[0] for r in db.execute('SELECT DISTINCT source_id FROM history_files')}
                db.executemany('DELETE FROM history_files WHERE source_id=?', [(key,) for key in old_sources - source_ids])
        statuses = []
        for source in sources:
            if self.stop.is_set():
                return
            state = {'id': source.id, 'module': source.module, 'label': source.label,
                     'environment': source.environment, 'path': str(source.path),
                     'state': 'ready', 'files': 0, 'errors': 0, 'message': ''}
            statuses.append(state)
            seen = set()
            try:
                if not source.path.exists():
                    state.update(state='missing', message='来源暂不可访问，已有索引保留')
                    continue
                if source.kind == 'fish':
                    seen.update(self._fish(source))
                    state['files'] = 1
                else:
                    root = source.path.resolve()
                    titles = codex_titles(source)
                    for path in ([source.path] if source.path.is_file() else source.path.rglob('*.jsonl')):
                        if self.stop.is_set():
                            return
                        if self.scan_deadline and time.monotonic() >= self.scan_deadline:
                            raise TimeoutError('聊天索引整理超时，本轮未读全')
                        if 'subagents' in path.relative_to(source.path).parts:
                            continue
                        if not path.resolve().is_relative_to(root):
                            continue
                        if path_filter is not None and not path_filter(str(path)):
                            continue
                        key = digest(source.id + ':' + str(path))
                        seen.add(key)
                        state['files'] += 1
                        try:
                            self._native(source, path, key, roles, titles)
                        except (OSError, ValueError, sqlite3.Error) as exc:
                            state['errors'] += 1
                            state['message'] = '部分文件读取失败：' + type(exc).__name__
                # Only remove vanished transcripts after a successful directory walk.
                if not state['errors'] and path_filter is None:
                    with self.connect() as db, db:
                        ids = [r[0] for r in db.execute('SELECT id FROM history_files WHERE source_id=?', (source.id,))]
                        db.executemany('DELETE FROM history_files WHERE id=?', [(key,) for key in ids if key not in seen])
                if state['errors']:
                    state['state'] = 'partial'
            except (OSError, ValueError, AttributeError, sqlite3.Error) as exc:
                state.update(state='error', message='来源读取失败：' + type(exc).__name__)
        self.source_status, self.last_scan, self.error = statuses, self.clock(), ''

    def _metadata(self, source, meta, roles):
        meta = dict(meta)
        meta.update(environment=source.environment, source_label=source.label, kind=source.kind)
        for field in ('native_id','cwd','model','provider','origin','title'):
            if field in meta:
                meta[field] = str(meta[field] or '')[:4000]
        meta['role'] = roles.get(meta['native_id']) or meta.get('role') or (
            '白龙' if 'cc-connect' in meta.get('origin', '') else 'Codex 客户端' if source.module == 'codex' else 'Claude')
        meta['project'] = project(meta.get('cwd', ''))
        if source.kind == 'claude':
            meta['claude_title_schema'] = 1
        return meta

    def _save_file(self, db, source, path, key, meta, signature, offset, head, inode):
        logical = digest(source.module + ':' + meta['native_id'])
        db.execute('''INSERT INTO history_files VALUES(?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET logical_id=excluded.logical_id,metadata=excluded.metadata,
            signature=excluded.signature,offset=excluded.offset,head=excluded.head,inode=excluded.inode''',
            (key, source.id, source.module, str(path), logical, json.dumps(meta, ensure_ascii=False), signature, offset, head, inode))

    def _save_messages(self, db, key, rows):
        db.executemany('''INSERT OR IGNORE INTO history_messages
            (file_id,event_id,position,role,kind,text,stamp,name) VALUES(?,?,?,?,?,?,?,?)''',
            [(key, row['event_id'], position, row['role'], row['kind'], row['text'], row['stamp'], row['name'])
             for position, row in rows])

    def _native(self, source, path, key, roles, titles):
        stat = path.stat()
        signature, inode = f'{stat.st_mtime_ns}:{stat.st_size}', str(stat.st_ino)
        with self.connect() as db, db, path.open('rb') as stream:
            old = db.execute('SELECT * FROM history_files WHERE id=?', (key,)).fetchone()
            if old and source.kind == 'claude' and json.loads(old['metadata']).get('claude_title_schema') != 1:
                old = None  # Rebuild old metadata once to recover previously ignored ai-title rows.
            if old and old['signature'] == signature and old['offset'] == stat.st_size:
                meta = self._metadata(source, json.loads(old['metadata']), roles)
                if meta['native_id'] in titles:
                    meta['title'] = titles[meta['native_id']]
                db.execute('UPDATE history_files SET metadata=? WHERE id=?', (json.dumps(meta, ensure_ascii=False), key))
                return
            head = digest(stream.read(min(4096, stat.st_size)).decode('utf-8', errors='replace'))
            # Small files' prefix grows on append. Validate the old prefix at its old length.
            old_size = int(old['signature'].split(':')[1]) if old else 0
            stream.seek(0)
            old_head = digest(stream.read(min(4096, old_size)).decode('utf-8', errors='replace')) if old else ''
            resume = bool(old and old['inode'] == inode and old_head == old['head']
                          and stat.st_size >= old_size and old['offset'] < stat.st_size)
            meta = json.loads(old['metadata']) if resume else {'native_id': path.stem, 'cwd': '', 'model': '', 'provider': ''}
            offset = old['offset'] if resume else 0
            if not resume:
                db.execute('DELETE FROM history_messages WHERE file_id=?', (key,))
            self._save_file(db, source, path, key, meta, signature, offset, head, inode)
            stream.seek(offset)
            batch = []
            while not self.stop.is_set():
                if self.scan_deadline and time.monotonic() >= self.scan_deadline:
                    raise TimeoutError('聊天索引整理超时')
                start = stream.tell()
                line = stream.readline(MAX_LINE + 1)
                if not line:
                    break
                if len(line) > MAX_LINE:
                    raise ValueError('单条记录过大')
                if not line.endswith(b'\n'):
                    try:
                        json.loads(line)
                    except ValueError:
                        stream.seek(start)
                        break  # An active writer may not have finished this record yet.
                try:
                    row = json.loads(line)
                    if not isinstance(row, dict):
                        continue
                    parsed = parse_codex(row, meta) if source.kind == 'codex' else parse_claude(row, meta)
                    if not meta.get('first_user'):
                        first = next((m['text'] for m in parsed if m['role'] == 'user' and m['kind'] == 'text'), '')
                        if first:
                            meta['first_user'] = first[:200]
                    batch.extend((start + i, message) for i, message in enumerate(parsed))
                    if len(batch) >= 300:
                        self._save_messages(db, key, batch)
                        batch = []
                except (ValueError, TypeError, KeyError):
                    continue
            self._save_messages(db, key, batch)
            meta = self._metadata(source, meta, roles)
            if meta['native_id'] in titles:
                meta['title'] = titles[meta['native_id']]
            self._save_file(db, source, path, key, meta, signature, stream.tell(), head, inode)

    def _fish(self, source):
        stat = source.path.stat()
        if stat.st_size > 32 * 1024 * 1024:
            raise ValueError('小鱼历史文件过大')
        data = json.loads(source.path.read_text(encoding='utf-8-sig'))
        keys = []
        with self.connect() as db, db:
            for suffix, meta, rows in parse_fish(data):
                key = digest(source.id + ':' + suffix)
                keys.append(key)
                meta['cwd'] = str(self.base.parent)
                meta['first_user'] = next((r['text'][:200] for r in rows if r['role'] == 'user'), '')
                meta = self._metadata(source, meta, {})
                self._save_file(db, source, source.path, key, meta, str(stat.st_mtime_ns), 0, '', '')
                db.execute('DELETE FROM history_messages WHERE file_id=?', (key,))
                self._save_messages(db, key, list(enumerate(rows)))
        return keys

    @staticmethod
    def _validate(module, limit, offset):
        if module not in ('codex', 'claude'):
            raise ValueError('仅支持 Codex 和 Claude 聊天记录')
        if type(limit) is not int or not 1 <= limit <= 100 or type(offset) is not int or not 0 <= offset <= 100000:
            raise ValueError('聊天记录分页参数无效')

    def sessions(self, module, query='', environment='all', actor='all', project_filter='all', limit=50, offset=0, refresh=False):
        self._validate(module, limit, offset)
        if not isinstance(query, str) or len(query) > 200:
            raise ValueError('搜索词请控制在 200 字以内')
        if environment not in ('all', 'wsl', 'windows', 'local'):
            raise ValueError('运行环境筛选无效')
        self.request_refresh(refresh)
        with self.connect() as db:
            files = [dict(r) for r in db.execute('SELECT * FROM history_files WHERE module=?', (module,))]
            stats = {r['logical_id']: dict(r) for r in db.execute('''SELECT f.logical_id,
                count(DISTINCT m.event_id) AS count,min(m.stamp) AS started,max(m.stamp) AS updated
                FROM history_files f JOIN history_messages m ON m.file_id=f.id
                WHERE f.module=? GROUP BY f.logical_id''', (module,))}
            # SQLite takes bare columns from the row selected by the single max().
            # Position breaks timestamp ties, so the preview is the last actual text.
            previews = {r['logical_id']: r['preview'] for r in db.execute('''SELECT f.logical_id,
                substr(m.text,1,200) AS preview,max(printf('%020.6f:%010d',m.stamp,m.position))
                FROM history_files f JOIN history_messages m ON m.file_id=f.id
                WHERE f.module=? AND m.kind='text' GROUP BY f.logical_id''', (module,))}
            matches = {}
            if query:
                pattern = '%' + query.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
                matches = {r['logical_id']: r['text'] for r in db.execute('''SELECT f.logical_id,m.text,max(m.stamp)
                    FROM history_messages m JOIN history_files f ON f.id=m.file_id
                    WHERE f.module=? AND m.kind='text' AND m.text LIKE ? ESCAPE '\\' GROUP BY f.logical_id''', (module, pattern))}
            groups = {}
            for file in files:
                key = file['logical_id']
                if key not in stats:
                    continue
                meta = json.loads(file['metadata'])
                groups.setdefault(key, []).append(meta)
            result, actors, projects = [], set(), set()
            for key, metas in groups.items():
                meta = metas[-1]
                environments = sorted({m['environment'] for m in metas})
                session_actors = sorted({m['role'] for m in metas})
                session_projects = sorted({m['project'] for m in metas})
                actors.update(session_actors)
                projects.update(session_projects)
                title = clean(meta.get('title') or meta.get('first_user') or '未命名会话').replace('\n', ' ')[:100]
                row = {'id': key, 'module': module, 'title': title, 'project': meta['project'],
                       'projects': session_projects, 'cwd': meta.get('cwd', ''), 'actors': session_actors,
                       'environments': environments, 'model': meta.get('model', ''), 'provider': meta.get('provider', ''),
                       'message_count': stats[key]['count'], 'started_at': iso(stats[key]['started']),
                       'updated_at': iso(stats[key]['updated']), 'snippet': '',
                       'preview': previews.get(key, ''), '_sort': stats[key]['updated']}
                if environment != 'all' and environment not in environments or actor != 'all' and actor not in session_actors:
                    continue
                if project_filter != 'all' and project_filter not in session_projects:
                    continue
                if query:
                    match = matches.get(key)
                    if not match and query.casefold() not in ' '.join([title, *session_projects, *session_actors, meta.get('cwd', '')]).casefold():
                        continue
                    if match:
                        at = match.casefold().find(query.casefold())
                        row['snippet'] = match[max(0, at - 45):max(0, at - 45) + 180]
                result.append(row)
        result.sort(key=lambda r: (r['_sort'], r['id']), reverse=True)
        page = result[offset:offset + limit]
        for row in page:
            row.pop('_sort', None)
        return {'module': module, 'sessions': page, 'total': len(result), 'offset': offset,
                'has_more': offset + len(page) < len(result), 'actors': sorted(actors), 'projects': sorted(projects), **self.status(module)}

    def detail(self, module, session_id, limit=80, offset=0):
        self._validate(module, limit, offset)
        if not isinstance(session_id, str) or len(session_id) != 64 or any(c not in '0123456789abcdef' for c in session_id):
            raise ValueError('会话编号无效')
        self.request_refresh()
        with self.connect() as db:
            files = list(db.execute('SELECT * FROM history_files WHERE module=? AND logical_id=?', (module, session_id)))
            if not files:
                return None
            # Mirrored/copied transcripts share a logical ID and event IDs.
            rows = list(db.execute('''SELECT m.event_id,m.role,m.kind,m.text,m.stamp,m.name,min(m.position) AS position
                FROM history_messages m JOIN history_files f ON f.id=m.file_id
                WHERE f.module=? AND f.logical_id=? GROUP BY m.event_id
                ORDER BY m.stamp DESC,position DESC,m.event_id DESC LIMIT ? OFFSET ?''',
                (module, session_id, limit + 1, offset)))
            more = len(rows) > limit
            messages = [dict(r, at=iso(r['stamp'])) for r in reversed(rows[:limit])]
            metas = [json.loads(f['metadata']) for f in files]
        meta = metas[-1]
        return {'id': session_id, 'module': module, 'title': clean(meta.get('title') or meta.get('first_user') or '未命名会话').replace('\n', ' ')[:100],
                'cwd': meta.get('cwd', ''), 'project': meta['project'], 'model': meta.get('model', ''),
                'provider': meta.get('provider', ''), 'actors': sorted({m['role'] for m in metas}),
                'environments': sorted({m['environment'] for m in metas}), 'messages': messages,
                'has_older': more, 'older_offset': offset + len(messages),
                'locations': [{'environment': m['environment'], 'label': m['source_label'], 'path': f['path']}
                              for f, m in zip(files, metas)], **self.status(module)}
