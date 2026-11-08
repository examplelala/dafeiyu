"""Discover transcript stores without reading credentials or changing native files."""
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path


@dataclass(frozen=True)
class Source:
    module: str
    kind: str
    path: Path
    environment: str
    label: str

    @property
    def id(self):
        return hashlib.sha256((self.module + ':' + self.kind + ':' + str(self.path)).encode()).hexdigest()


def discover(base):
    """An optional deployment file replaces discovery, useful for extra homes/tests."""
    config = Path(base) / 'chat-history-sources.json'
    if config.exists():
        rows = json.loads(config.read_text(encoding='utf-8-sig'))
        if not isinstance(rows, list):
            raise ValueError('聊天记录来源配置应为数组')
        result = []
        for row in rows:
            if (not isinstance(row, dict) or row.get('module') not in ('codex', 'claude')
                    or row.get('kind') not in ('codex', 'claude', 'fish')
                    or row.get('module') != ('claude' if row.get('kind') == 'claude' else 'codex')
                    or row.get('environment') not in ('wsl', 'windows', 'local')):
                raise ValueError('聊天记录来源配置无效')
            path = Path(row['path']).expanduser()
            if not path.is_absolute():
                raise ValueError('聊天记录来源必须使用绝对路径')
            result.append(Source(row['module'], row['kind'], path, row['environment'], row.get('label') or path.name))
        return result

    homes = []
    if os.name == 'nt':
        homes.append((Path.home(), 'windows'))
        distro = os.environ.get('REMINDER_WSL_DISTRO', 'Ubuntu')
        user = os.environ.get('REMINDER_WSL_USER', 'karl')
        homes.append((Path(os.environ.get('HISTORY_WSL_HOME', rf'\\wsl.localhost\{distro}\home\{user}')), 'wsl'))
    else:
        environment = 'wsl' if 'microsoft' in os.uname().release.lower() or os.environ.get('WSL_DISTRO_NAME') else 'local'
        homes.append((Path.home(), environment))
        override = os.environ.get('HISTORY_WINDOWS_HOME')
        if override:
            homes.append((Path(override), 'windows'))
        else:
            users = Path('/mnt/c/Users')
            if users.is_dir():
                homes.extend((p, 'windows') for p in users.iterdir()
                             if p.is_dir() and p.name not in ('Public', 'Default', 'Default User', 'All Users')
                             and ((p / '.codex').is_dir() or (p / '.claude').is_dir()))
    sources = []
    for home, side in homes:
        profiles = [home / '.codex']
        try:
            profiles += sorted(p for p in home.glob('.codex-*') if p.is_dir() and (p / 'sessions').is_dir())
        except OSError:
            pass
        for profile in profiles:
            for directory in ('sessions', 'archived_sessions'):
                path = profile / directory
                if directory == 'sessions' or path.is_dir():
                    sources.append(Source('codex', 'codex', path, side, profile.name + (' · 已归档' if directory != 'sessions' else '')))
        sources.append(Source('claude', 'claude', home / '.claude/projects', side, 'Claude Code'))
    fish_data = Path(os.environ.get('FISH_DATA', Path(base).parent / 'companion/data'))
    sources.append(Source('codex', 'fish', fish_data / 'pet-home/dsh-pet/memory.json',
                          'windows' if os.name == 'nt' or Path('/mnt/c/Windows').is_dir() else 'local', '小鱼历史'))
    return list({s.id: s for s in sources}.values())


def bridge_roles(sources):
    """Use bridge IDs for attribution; never import its duplicate text mirror."""
    roles = {}
    homes = set()
    for source in sources:
        if source.kind in ('codex', 'claude'):
            homes.add(source.path.parent.parent)
    for home in homes:
        folder = home / '.cc-connect/sessions'
        try:
            paths = list(folder.glob('*.json'))
        except OSError:
            continue
        for path in paths:
            if '.remote.' in path.name:
                continue
            role = '大小姐' if path.name.startswith('daxiaojie_') else '白龙' if path.name.startswith('codex-deepseek_') else ''
            if not role:
                continue
            try:
                if path.stat().st_size > 20 * 1024 * 1024:
                    continue
                data = json.loads(path.read_text(encoding='utf-8-sig'))
                records = data.get('sessions') or {}
                for row in records.values() if isinstance(records, dict) else records:
                    if isinstance(row, dict) and row.get('agent_session_id'):
                        roles[row['agent_session_id']] = role
            except (OSError, ValueError, AttributeError):
                continue
    return roles


def codex_titles(source):
    titles = {}
    if source.kind != 'codex':
        return titles
    try:
        with (source.path.parent / 'session_index.jsonl').open(encoding='utf-8-sig') as stream:
            for line in stream:
                try:
                    row = json.loads(line)
                    if isinstance(row, dict) and isinstance(row.get('id'), str) and isinstance(row.get('thread_name'), str):
                        titles[row['id']] = row['thread_name'][:180]
                except ValueError:
                    continue
    except OSError:
        pass
    return titles
