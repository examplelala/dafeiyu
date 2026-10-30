"""Optional Cloudflare tunnel lifecycle, independent of reminder execution."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time

URL_PATTERN = r'https://[a-z0-9-]+\.trycloudflare\.com'


def cloudflared_executable():
    exe = shutil.which('cloudflared')
    if not exe and os.name == 'nt':
        fallback = Path('C:/Program Files (x86)/cloudflared/cloudflared.exe')
        if fallback.exists():
            exe = str(fallback)
    if not exe:
        raise RuntimeError('未找到 cloudflared，请先安装或加入 PATH')
    return exe


class TunnelManager:
    def __init__(self, port, base, on_change=None, launcher=None, find_executable=None, timeout=90):
        self.port = port
        self.base = Path(base)
        self.on_change = on_change
        self.launcher = launcher or subprocess.Popen
        self.find_executable = find_executable or cloudflared_executable
        self.timeout = timeout
        self.lock = threading.RLock()
        self.state = 'disabled'
        self.url = None
        self.error = ''
        self.process = None
        self.generation = 0
        self.cancel = threading.Event()

    def snapshot(self):
        with self.lock:
            return {'status': self.state, 'url': self.url, 'error': self.error,
                    'pid': self.process.pid if self.process else None}

    def changed(self):
        if self.on_change:
            self.on_change(self.snapshot())

    def start(self):
        with self.lock:
            if self.state in ('starting', 'running'):
                return self.snapshot()
            if self.state == 'stopping':
                raise ValueError('公网访问正在关闭，请稍候再开启')
            self.generation += 1
            generation = self.generation
            self.cancel = threading.Event()
            cancel = self.cancel
            self.state, self.url, self.error = 'starting', None, ''
        self.changed()
        threading.Thread(target=self._watch, args=(generation, cancel), daemon=True).start()
        return self.snapshot()

    def _watch(self, generation, cancel):
        proc = None
        try:
            exe = self.find_executable()
            log = self.base / 'cloudflared-console.log'
            with self.lock:
                if generation != self.generation:
                    return
                log.write_text('', encoding='utf-8')
                proc = self.launcher([exe, 'tunnel', '--url', f'http://127.0.0.1:{self.port}',
                                      '--protocol', 'http2', '--edge-ip-version', '4', '--no-autoupdate',
                                      '--logfile', str(log), '--loglevel', 'info'],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
                self.process = proc
            self.changed()
            deadline = time.monotonic() + self.timeout
            while not cancel.is_set():
                if proc.poll() is not None:
                    raise RuntimeError('公网连接已退出，请重新开启；详情见 cloudflared-console.log')
                with self.lock:
                    if generation != self.generation:
                        return
                    ready = self.state == 'running'
                if not ready:
                    text = log.read_text(encoding='utf-8', errors='replace')
                    match = re.search(URL_PATTERN, text)
                    if match:
                        with self.lock:
                            if generation != self.generation:
                                return
                            self.state, self.url = 'running', match.group()
                        self.changed()
                    elif time.monotonic() >= deadline:
                        raise RuntimeError('获取公网地址超时，请重试；详情见 cloudflared-console.log')
                cancel.wait(0.25 if not ready else 1)
        except Exception as exc:
            with self.lock:
                current = generation == self.generation
            if not current:
                return
            if proc and proc.poll() is None:
                self._terminate(proc)
            with self.lock:
                if generation != self.generation:
                    return
                self.state, self.url, self.error, self.process = 'error', None, str(exc), None
            self.changed()

    @staticmethod
    def _terminate(proc):
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)

    def stop(self):
        with self.lock:
            if self.state == 'stopping':
                return self.snapshot()
            self.generation += 1
            self.cancel.set()
            proc = self.process
            self.state, self.url, self.error = 'stopping', None, ''
        self.changed()
        try:
            if proc:
                self._terminate(proc)
        except Exception as exc:
            with self.lock:
                self.state, self.error = 'error', '关闭公网连接失败：' + str(exc)
            self.changed()
            raise
        with self.lock:
            self.state, self.process = 'disabled', None
        self.changed()
        return self.snapshot()
