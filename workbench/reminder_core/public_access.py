"""Keep the configured domain tunnel with the Windows workbench process."""
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import threading
import time
import uuid

from .tunnel import cloudflared_executable, TunnelManager

LOG = logging.getLogger(__name__)


class PublicAccess:
    RECHECK_SECONDS = 1
    RETRY_INITIAL = 1
    RETRY_MAX = 30
    RETRY_RESET_SECONDS = 60

    def __init__(self, base):
        self.directory = Path(base) / 'public-access'
        path = self.directory / 'config.json'
        self.hosts = set()
        self.tunnel_id = None
        self.process = None
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._watcher = None
        self._started_at = 0
        if not path.exists():
            return
        config = json.loads(path.read_text(encoding='utf-8-sig'))
        hosts = config.get('hosts')
        if (not isinstance(hosts, list) or not hosts or
                any(not isinstance(host, str) or
                    not re.fullmatch(r'[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?', host)
                    for host in hosts)):
            raise ValueError('public-access/config.json 中的 hosts 必须是域名列表')
        self.hosts = set(hosts)
        self.tunnel_id = str(uuid.UUID(config['tunnel_id']))

    def start(self):
        if not self.tunnel_id or os.name != 'nt':
            return
        config = self.directory / 'tunnel.yml'
        if not config.is_file():
            raise RuntimeError('固定域名的隧道配置不存在：public-access/tunnel.yml')
        with self._lock:
            if self._stop.is_set() or self._watcher is not None:
                return
            try:
                self._launch()
            except Exception as exc:
                LOG.warning('Named tunnel startup failed; will retry (%s)', type(exc).__name__)
            self._watcher = threading.Thread(target=self._watch, daemon=True, name='named-tunnel-recovery')
            self._watcher.start()

    def _launch(self):
        config = self.directory / 'tunnel.yml'
        self.process = subprocess.Popen([
            cloudflared_executable(), 'tunnel', '--config', str(config),
            '--protocol', 'http2', '--edge-ip-version', '4', '--no-autoupdate',
            '--logfile', str(self.directory / 'cloudflared.log'),
            'run', self.tunnel_id,
        ], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
        self._started_at = time.monotonic()

    def _watch(self):
        delay = self.RETRY_INITIAL
        while not self._stop.wait(self.RECHECK_SECONDS):
            with self._lock:
                if self.process is not None and self.process.poll() is None:
                    if time.monotonic() - self._started_at >= self.RETRY_RESET_SECONDS:
                        delay = self.RETRY_INITIAL
                    continue
                self.process = None
            if self._stop.wait(delay):
                return
            with self._lock:
                if self._stop.is_set():
                    return
                try:
                    self._launch()
                except Exception as exc:
                    LOG.warning('Named tunnel restart failed; will retry (%s)', type(exc).__name__)
            delay = min(delay * 2, self.RETRY_MAX)

    def close(self):
        self._stop.set()
        with self._lock:
            if self.process is not None:
                TunnelManager._terminate(self.process)
                self.process = None
        if self._watcher is not None:
            self._watcher.join(timeout=2)
