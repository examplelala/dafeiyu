"""Local, bounded background PPT -> PDF conversion. Source access is rechecked on every request."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
import zipfile

from .file_browser import FileError, open_readonly

SLIDE_SUFFIXES = {'.ppt', '.pptx', '.pptm', '.ppsx'}
SOURCE_BYTES = 32 * 1024 * 1024
PDF_BYTES = 100 * 1024 * 1024
CACHE_BYTES = 512 * 1024 * 1024
CONVERT_TIMEOUT = 90
WORKER = Path(__file__).resolve().parents[1] / 'tools' / 'render-slides.ps1'


def powershell():
    if os.name != 'nt':
        return None
    return str(Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32' /
               'WindowsPowerShell' / 'v1.0' / 'powershell.exe')


def convert(source, output, closing, timeout):
    """The watchdog only terminates the helper and the PowerPoint instance it owns."""
    executable = powershell()
    if executable is None:
        raise RuntimeError('幻灯片版式预览需要 Windows PowerPoint')
    owner = output.with_suffix('.owner.json')
    command = [executable, '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
               '-File', str(WORKER), '-Source', str(source), '-Destination', str(output), '-OwnerFile', str(owner)]
    options = {'creationflags': subprocess.CREATE_NO_WINDOW}
    process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, **options)
    started = time.monotonic()
    try:
        while process.poll() is None:
            if closing.wait(.2):
                raise RuntimeError('预览转换已停止')
            if time.monotonic() - started > timeout:
                raise RuntimeError('幻灯片转换超时，可稍后重试或下载原文件')
        if process.returncode:
            raise RuntimeError('幻灯片转换未完成；请确认 PowerPoint 可用且没有正在编辑的演示文稿')
    finally:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=5)
        if owner.exists():
            try:
                subprocess.run([executable, '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
                                '-File', str(WORKER), '-OwnerFile', str(owner), '-Cleanup'],
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               timeout=10, **options)
            except (OSError, subprocess.TimeoutExpired):
                pass


def fingerprint(path, file):
    from .file_transfer import file_etag
    info = os.fstat(file.fileno())
    # Reuse the NTFS USN validator when available, including same-size edits
    # whose last-write timestamp was restored by another application.
    identity = ('slides-pdf-v1', str(path), file_etag(file, info))
    return hashlib.sha256(repr(identity).encode('utf-8')).hexdigest()


def validate_source(file, path):
    if path.suffix.casefold() not in SLIDE_SUFFIXES:
        raise FileError(415, '此文件不是支持的演示文稿')
    if os.fstat(file.fileno()).st_size > SOURCE_BYTES:
        raise FileError(413, '演示文稿过大，请下载原文件查看')
    # Keep expanded packages bounded before invoking the native renderer.
    if path.suffix.casefold() != '.ppt':
        try:
            with zipfile.ZipFile(file) as archive:
                entries = archive.infolist()
                if len(entries) > 10000 or sum(item.file_size for item in entries) > 256 * 1024 * 1024:
                    raise FileError(413, '演示文稿结构过大，请下载原文件查看')
        except zipfile.BadZipFile:
            raise FileError(415, '演示文稿已加密或损坏，请下载原文件查看')
        finally:
            file.seek(0)


class SlidePreviews:
    def __init__(self, library, *, converter=None, timeout=CONVERT_TIMEOUT):
        self.library = library
        self.root = library.base / 'preview-cache'
        self.converter = converter if converter is not None else (convert if powershell() else None)
        self.timeout = timeout
        self.lock = threading.RLock()
        self.slot = threading.Semaphore(1)
        self.closing = threading.Event()
        self.jobs = {}

    def request(self, value):
        file, path = self.library.open_file(value)
        with file:
            validate_source(file, path)
            key = fingerprint(path, file)
        with self.lock:
            if self.closing.is_set():
                raise FileError(503, '服务正在关闭')
            target = self.root / (key + '.pdf')
            if target.is_file():
                return {'status': 'ready'}
            if self.converter is None:
                return {'status': 'unavailable', 'message': '当前环境没有可用的幻灯片转换器'}
            previous = self.jobs.get(key)
            if previous and (previous['status'] in ('queued', 'running') or
                             previous['status'] == 'failed' and time.monotonic() - previous['updated'] < 30):
                return self._state(previous)
            if sum(job['status'] in ('queued', 'running') for job in self.jobs.values()) >= 3:
                return {'status': 'busy', 'message': '其他幻灯片正在准备预览，请稍候…'}
            self.root.mkdir(parents=True, exist_ok=True)
            job = {'status': 'queued', 'message': '', 'updated': time.monotonic()}
            self.jobs[key] = job
            for old in list(self.jobs):
                if len(self.jobs) <= 32:
                    break
                if self.jobs[old]['status'] not in ('queued', 'running'):
                    del self.jobs[old]
            thread = threading.Thread(target=self._run, args=(key, path, job), daemon=True, name='slide-preview')
            job['thread'] = thread
            thread.start()
            return self._state(job)

    @staticmethod
    def _state(job):
        return {'status': job['status'], 'message': job['message']}

    def _run(self, key, path, job):
        acquired = False
        try:
            while not self.closing.is_set():
                if self.slot.acquire(timeout=.2):
                    acquired = True
                    break
            if not acquired:
                raise RuntimeError('预览转换已停止')
            with self.lock:
                job['status'] = 'running'
            with tempfile.TemporaryDirectory(prefix='job-', dir=self.root) as temporary:
                folder = Path(temporary)
                source, output = folder / ('source' + path.suffix.casefold()), folder / 'preview.pdf'
                file, actual = self.library.open_file(str(path))
                with file:
                    validate_source(file, actual)
                    if fingerprint(actual, file) != key:
                        raise RuntimeError('文件已发生变化，请重新打开预览')
                    with source.open('wb') as snapshot:
                        shutil.copyfileobj(file, snapshot, 256 * 1024)
                    if fingerprint(actual, file) != key:
                        raise RuntimeError('文件已发生变化，请重新打开预览')
                self.converter(source, output, self.closing, self.timeout)
                if self.closing.is_set():
                    raise RuntimeError('预览转换已停止')
                if not output.is_file() or not 8 <= output.stat().st_size <= PDF_BYTES:
                    raise RuntimeError('生成的预览过大或不完整，请下载原文件查看')
                with output.open('rb') as result:
                    if result.read(5) != b'%PDF-':
                        raise RuntimeError('未生成有效的 PDF 预览，请下载原文件查看')
                with self.lock:
                    os.replace(output, self.root / (key + '.pdf'))
                    self._prune(key)
                    job.update(status='ready', updated=time.monotonic())
        except (OSError, RuntimeError, ValueError, FileError, subprocess.SubprocessError):
            # Native conversion errors must not expose local paths or document data.
            with self.lock:
                job.update(status='failed', message='版式预览生成失败或超时；可稍后重试，或下载原文件查看', updated=time.monotonic())
        finally:
            if acquired:
                self.slot.release()

    def _prune(self, keep):
        files = sorted(self.root.glob('*.pdf'), key=lambda path: path.stat().st_mtime, reverse=True)
        total = 0
        for index, path in enumerate(files):
            total += path.stat().st_size
            if path.stem != keep and (index >= 32 or total > CACHE_BYTES):
                try:
                    path.unlink()
                except OSError:
                    pass  # A PDF being streamed on Windows can remain until the next prune.

    def open_pdf(self, value):
        # The cache is never addressable directly: authorization and source revision
        # are checked even for Range/HEAD requests and after a service restart.
        source, path = self.library.open_file(value)
        with source:
            validate_source(source, path)
            key = fingerprint(path, source)
        with self.lock:
            target = self.root / (key + '.pdf')
            if not target.is_file():
                raise FileError(409, '幻灯片预览尚未准备好，或原文件已变化，请重新打开预览')
            result = open_readonly(target)
        return result, path

    def close(self):
        self.closing.set()
        with self.lock:
            threads = [job['thread'] for job in self.jobs.values() if job.get('thread')]
        deadline = time.monotonic() + 3
        for thread in threads:
            thread.join(max(0, deadline - time.monotonic()))
