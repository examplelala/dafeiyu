"""Read-only local files. Production runs on Windows; Linux exposes only test roots."""
from __future__ import annotations

from collections import deque
import ctypes
import json
import os
from pathlib import Path, PureWindowsPath
import re
import stat
import threading
import time
import uuid


class FileError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


PRIVATE_DIRS = {'.git', '.ssh', '.aws', '.azure', '.gnupg', '.cc-connect',
                'public-access', 'input-secrets', 'system volume information', '$recycle.bin'}
PRIVATE_NAMES = {'remote-access.key', 'auth.json', 'credentials', 'credentials.json',
                 '.netrc', '_netrc', '.npmrc', '.pypirc', '.claude.json',
                 'map-config.json', 'notify-channel.json', 'file-downloads.jsonl'}
SECRET_SUFFIXES = {'.key', '.pem', '.p12', '.pfx', '.keystore'}
SEARCH_SKIP = {'node_modules', '__pycache__', '.venv', 'venv'}
PAGE_SIZE = 100
LIST_SCAN_LIMIT = 50000


def normalize_windows(value):
    """Reject device/UNC/drive-relative/ADS paths before touching the filesystem."""
    if not isinstance(value, str) or len(value) > 4096 or any(ord(c) < 32 for c in value):
        raise FileError(400, '路径无效')
    value = value.replace('/', '\\')
    if not re.match(r'^[A-Za-z]:\\', value) or value.startswith('\\') or ':' in value[2:]:
        raise FileError(400, '请输入本地磁盘的完整路径，例如 F:\\文件夹')
    parts = PureWindowsPath(value).parts[1:]
    for part in parts:
        if (part in ('.', '..') or part.endswith((' ', '.')) or
                re.search(r'[<>"|?*]', part) or
                re.fullmatch(r'(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?', part, re.I)):
            raise FileError(400, '路径包含不支持的名称')
    # PureWindowsPath normalizes standalone dots; reject them in the original too.
    if any(p in ('.', '..') for p in value[3:].split('\\')):
        raise FileError(400, '路径不能包含 . 或 ..')
    return str(PureWindowsPath(value))


def local_volumes():
    if os.name != 'nt':
        return []
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.GetDriveTypeW.argtypes = [ctypes.c_wchar_p]
    mask = kernel.GetLogicalDrives()
    # Fixed and removable disks only. Never probe SMB shares or optical drives.
    return [Path(f'{chr(65 + n)}:/') for n in range(26)
            if mask & (1 << n) and kernel.GetDriveTypeW(f'{chr(65 + n)}:\\') in (2, 3)]


def final_handle_path(file):
    if os.name == 'nt':
        import msvcrt
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        get_name = kernel.GetFinalPathNameByHandleW
        get_name.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32]
        get_name.restype = ctypes.c_uint32
        buffer = ctypes.create_unicode_buffer(32768)
        size = get_name(msvcrt.get_osfhandle(file.fileno()), buffer, len(buffer), 0)
        if not size or size >= len(buffer):
            raise FileError(403, '无法确认文件的实际路径')
        value = buffer.value
        if not value.startswith('\\\\?\\') or value.startswith('\\\\?\\UNC\\'):
            raise FileError(403, '只支持本地磁盘文件')
        return Path(normalize_windows(value[4:]))
    return Path(os.readlink(f'/proc/self/fd/{file.fileno()}'))


def open_readonly(path):
    if os.name == 'nt':
        import msvcrt
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        create = kernel.CreateFileW
        create.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
                           ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
        create.restype = ctypes.c_void_p
        # Deny writes/deletion for the lifetime of this handle, so one download is
        # consistent. A file already open for writing can correctly fail with 423.
        handle = create(str(path), 0x80000000, 1, None, 3, 0x08000000, None)
        if handle == ctypes.c_void_p(-1).value:
            error = ctypes.get_last_error()
            if error in (32, 33):
                raise FileError(423, '文件正被其他程序写入或独占，请稍后下载')
            if error == 5:
                raise PermissionError()
            raise OSError(error, '无法打开文件')
        try:
            fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
        except Exception:
            kernel.CloseHandle.argtypes = [ctypes.c_void_p]
            kernel.CloseHandle(handle)
            raise
        return os.fdopen(fd, 'rb', buffering=0)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    return os.fdopen(fd, 'rb', buffering=0)


class FileBrowser:
    def __init__(self, base, *, volumes=None, shortcuts=None):
        self.base = Path(base).resolve()
        # Test services never inherit access to the host's entire Linux filesystem.
        self._volumes = [Path(p).resolve() for p in volumes] if volumes is not None else None
        if self._volumes is None and os.name != 'nt':
            self._volumes = [self.base]
        project = self.base.parent
        workspace = project.parent / 'hema' / 'project' / 'claude-web'
        self.shortcuts = shortcuts if shortcuts is not None else [
            ('求职', workspace / '求职_秋招2026'), ('中期答辩', workspace / '中期答辩汇报'),
            ('论文', workspace / 'workspace' / '论文_D2Diag_蒸馏式即时认知诊断'),
            ('产出', project / 'output')]
        self.download_slots = threading.BoundedSemaphore(3)
        self.preview_slots = threading.BoundedSemaphore(2)
        self._search_slots = threading.BoundedSemaphore(2)
        self._lock = threading.RLock()
        self._jobs = {}
        self._audit_lock = threading.Lock()
        self._closing = threading.Event()
        from .slide_preview import SlidePreviews
        self.slides = SlidePreviews(self)

    def volumes(self):
        return self._volumes if self._volumes is not None else local_volumes()

    def _protected(self, path):
        parts = [p.casefold() for p in path.parts]
        name = path.name.casefold()
        if (any(p in PRIVATE_DIRS for p in parts) or name in PRIVATE_NAMES or name.startswith('file-downloads.jsonl') or
                name == '.env' or name.startswith('.env.') or
                path.suffix.casefold() in SECRET_SUFFIXES or name.startswith(('id_rsa', 'id_ed25519'))):
            return True
        # Browser sign-in data and Windows credential storage are not documents.
        lowered = '/'.join(parts)
        if any(v in lowered for v in ('/google/chrome/user data', '/microsoft/edge/user data',
                                      '/mozilla/firefox/profiles', '/microsoft/credentials',
                                      '/microsoft/protect', '/windows/system32/config')):
            return True
        if path.is_relative_to(self.base):
            if any(p in ('input-cache', 'preview-cache', 'worker-state', 'auto-state') for p in parts):
                return True
            if re.search(r'\.(?:sqlite3?|db)(?:-wal|-shm|-journal)?$', name):
                return True
        return False

    def resolve(self, value, *, directory=None):
        if not isinstance(value, str) or not value or len(value) > 4096 or any(ord(c) < 32 for c in value):
            raise FileError(400, '请输入完整路径')
        if os.name == 'nt':
            value = normalize_windows(value)
        elif not value.startswith('/') or '..' in Path(value).parts:
            raise FileError(400, '请输入完整路径')
        raw = Path(value)
        if self._protected(raw):
            raise FileError(403, '该位置包含内部数据或凭据，已自动保护')
        path = raw.resolve(strict=True)
        if not any(path.is_relative_to(root) for root in self.volumes()):
            raise FileError(403, '只支持本机磁盘中的文件')
        if self._protected(path):
            raise FileError(403, '该位置包含内部数据或凭据，已自动保护')
        mode = path.stat().st_mode
        if directory is True and not stat.S_ISDIR(mode):
            raise FileError(400, '请选择文件夹；文件请使用下载按钮')
        if directory is False and not stat.S_ISREG(mode):
            raise FileError(400, '只支持下载普通文件')
        return path

    def locations(self):
        volumes = [{'name': str(p) if os.name == 'nt' else '测试空间', 'path': str(p)} for p in self.volumes()]
        shortcuts = []
        for name, value in self.shortcuts:
            try:
                path = self.resolve(str(value), directory=True)
            except (FileError, OSError, ValueError):
                continue
            shortcuts.append({'name': name, 'path': str(path)})
        return {'volumes': volumes, 'shortcuts': shortcuts, 'platform': 'windows' if os.name == 'nt' else 'test'}

    def breadcrumbs(self, path):
        root = next(p for p in self.volumes() if path.is_relative_to(p))
        result = [{'name': str(root) if os.name == 'nt' else '测试空间', 'path': str(root)}]
        here = root
        for name in path.relative_to(root).parts:
            here = here / name
            result.append({'name': name, 'path': str(here)})
        return result

    def entry(self, path):
        from .file_types import describe
        resolved = self.resolve(str(path))
        info = resolved.stat()
        is_dir = stat.S_ISDIR(info.st_mode)
        if not is_dir and not stat.S_ISREG(info.st_mode):
            raise FileError(403, '不支持此类型')
        return {'name': path.name, 'path': str(resolved), 'directory': is_dir,
                'size': None if is_dir else info.st_size, 'modified': info.st_mtime,
                **describe(path.name, is_dir)}

    def listing(self, value, offset=0):
        if not 0 <= offset <= LIST_SCAN_LIMIT:
            raise FileError(400, '分页参数无效')
        path = self.resolve(value, directory=True)
        entries, skipped, scanned, limited = [], 0, 0, False
        started = time.monotonic()
        with os.scandir(path) as iterator:
            for item in iterator:
                scanned += 1
                if scanned > LIST_SCAN_LIMIT or time.monotonic() - started > 5:
                    limited = True
                    break
                try:
                    entries.append(self.entry(Path(item.path)))
                except (FileError, OSError, ValueError):
                    skipped += 1
        entries.sort(key=lambda r: (not r['directory'], r['name'].casefold()))
        end = offset + PAGE_SIZE
        return {'path': str(path), 'breadcrumbs': self.breadcrumbs(path),
                'entries': entries[offset:end], 'offset': offset, 'total': len(entries),
                'next_offset': end if end < len(entries) else None, 'limited': limited, 'skipped': skipped}

    def open_file(self, value):
        path = self.resolve(value, directory=False)
        file = open_readonly(path)
        try:
            actual = self.resolve(str(final_handle_path(file)), directory=False)
            if not os.path.samestat(os.fstat(file.fileno()), actual.stat()):
                raise FileError(409, '文件发生变化，请刷新后重试')
            if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
                raise FileError(400, '只支持下载普通文件')
            return file, actual
        except BaseException:
            file.close()
            raise

    def audit(self, path, size, sent, outcome):
        row = {'time': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'path': str(path),
               'size': size, 'sent': sent, 'outcome': outcome}
        with self._audit_lock:
            target = self.base / 'file-downloads.jsonl'
            if target.exists() and target.stat().st_size > 5 * 1024 * 1024:
                os.replace(target, target.with_suffix('.jsonl.1'))
            with target.open('a', encoding='utf-8') as file:
                file.write(json.dumps(row, ensure_ascii=False) + '\n')

    def start_search(self, value, query):
        path = self.resolve(value, directory=True)
        if not isinstance(query, str) or not 1 <= len(query.strip()) <= 120:
            raise FileError(400, '文件名关键词需要 1–120 个字符')
        with self._lock:
            if self._closing.is_set():
                raise FileError(503, '服务正在关闭')
            for job in self._jobs.values():
                job['cancel'].set()
            if not self._search_slots.acquire(blocking=False):
                raise FileError(429, '上一项搜索正在结束，请稍后重试')
            identity = uuid.uuid4().hex
            job = {'id': identity, 'path': str(path), 'query': query.strip(), 'status': 'running',
                   'entries': [], 'scanned': 0, 'skipped': 0, 'reason': '', 'cancel': threading.Event()}
            self._jobs[identity] = job
            while len(self._jobs) > 8:
                del self._jobs[next(iter(self._jobs))]
            thread = threading.Thread(target=self._search, args=(job, path), daemon=True)
            job['thread'] = thread
            thread.start()
            return self.search_state(identity)

    def search_state(self, identity):
        with self._lock:
            job = self._jobs.get(identity)
            if job is None:
                raise FileError(404, '搜索已过期，请重新搜索')
            return {key: list(value) if key == 'entries' else value for key, value in job.items()
                    if key not in ('cancel', 'thread')}

    def cancel_search(self, identity):
        with self._lock:
            if identity not in self._jobs:
                raise FileError(404, '搜索已结束或过期')
            self._jobs[identity]['cancel'].set()
        return self.search_state(identity)

    def _search(self, job, root):
        queue = deque([root])
        started = time.monotonic()
        query = job['query'].casefold()
        try:
            while queue:
                with self._lock:
                    if job['cancel'].is_set() or self._closing.is_set():
                        job['status'] = 'cancelled'
                        return
                    if time.monotonic() - started > 30:
                        job.update(status='limited', reason='达到扫描时间上限，请缩小目录范围')
                        return
                path = queue.popleft()
                # Revalidate each directory; links are not recursively followed.
                try:
                    self.resolve(str(path), directory=True)
                    iterator = os.scandir(path)
                except (FileError, OSError, ValueError):
                    with self._lock:
                        job['skipped'] += 1
                    continue
                with iterator:
                    for item in iterator:
                        with self._lock:
                            if job['cancel'].is_set() or self._closing.is_set():
                                job['status'] = 'cancelled'
                                return
                            if (job['scanned'] >= 100000 or len(queue) >= 10000 or
                                    len(job['entries']) >= 200 or time.monotonic() - started > 30):
                                job.update(status='limited', reason='达到扫描时间、数量或结果上限，请缩小目录范围')
                                return
                            job['scanned'] += 1
                        try:
                            candidate = Path(item.path)
                            if self._protected(candidate):
                                raise FileError(403, '')
                            is_dir = item.is_dir(follow_symlinks=False)
                            is_link = item.is_symlink() or bool(getattr(item.stat(follow_symlinks=False), 'st_file_attributes', 0) & 0x400)
                            if is_dir and not is_link:
                                if item.name.casefold() in SEARCH_SKIP:
                                    with self._lock:
                                        job['skipped'] += 1
                                else:
                                    queue.append(candidate)
                            if query in item.name.casefold():
                                row = self.entry(candidate)
                                row['relative'] = str(candidate.relative_to(root))
                                with self._lock:
                                    job['entries'].append(row)
                        except (FileError, OSError, ValueError):
                            with self._lock:
                                job['skipped'] += 1
            with self._lock:
                job['status'] = 'cancelled' if job['cancel'].is_set() else 'completed'
        except Exception:
            with self._lock:
                job.update(status='failed', reason='搜索中断，请缩小范围后重试')
        finally:
            self._search_slots.release()

    def close(self):
        self._closing.set()
        self.slides.close()
        with self._lock:
            jobs = list(self._jobs.values())
            for job in jobs:
                job['cancel'].set()
        for job in jobs:
            job['thread'].join(timeout=.5)
