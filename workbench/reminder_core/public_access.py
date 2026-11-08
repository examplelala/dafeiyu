"""Keep the configured domain tunnel with the Windows workbench process."""
import json
import os
from pathlib import Path
import re
import subprocess
import uuid

from .tunnel import cloudflared_executable, TunnelManager


class PublicAccess:
    def __init__(self, base):
        self.directory = Path(base) / 'public-access'
        path = self.directory / 'config.json'
        self.hosts = set()
        self.tunnel_id = None
        self.process = None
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
        self.process = subprocess.Popen([
            cloudflared_executable(), 'tunnel', '--config', str(config),
            '--protocol', 'http2', '--edge-ip-version', '4', '--no-autoupdate',
            '--logfile', str(self.directory / 'cloudflared.log'),
            'run', self.tunnel_id,
        ], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)

    def close(self):
        if self.process is not None:
            TunnelManager._terminate(self.process)
            self.process = None
