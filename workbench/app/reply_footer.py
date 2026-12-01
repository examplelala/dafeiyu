"""Per-agent reply footer lines shared by the main chat and local windows.

The Feishu card footer already carries Claude's context/token line for 大小姐.
For the bridge windows and Antigravity, the workbench renders the same shape
with the metadata it actually has; context remaining is read from the Claude
transcript when available, and Antigravity uses its weekly quota instead.
"""
from __future__ import annotations
import json
import os
from datetime import datetime, timezone
from pathlib import Path

FOOTERS = {
    'daxiaojie': {'model': 'DeepSeek V4.1 Flash（国内）', 'effort': '高',
                  'project': 'dafeiyu', 'path': r'F:\dafeiyu'},
    'hakimi': {'model': 'Gemini 4 Hydrogen (Medium)', 'effort': '中',
               'project': 'dafeiyu', 'path': r'F:\dafeiyu'},
}

_PATH_CACHE = {}
_TRANSCRIPT_CACHE = {}
_ANTIGRAVITY_CACHE = {}


def lines(agent_id, duration='', context=''):
    """Return footer lines: model/effort/duration, context/project, path."""
    config = FOOTERS.get(agent_id)
    if not config:
        return []
    duration = (duration or '').strip()
    head = ' · '.join(part for part in (config['model'], config['effort'], duration) if part)
    middle = '项目 ' + config['project']
    if context:
        middle = '上下文剩余 ' + context + ' · ' + middle
    return [head, middle, config['path']]


def _claude_home():
    if os.name == 'nt':
        from core import wsl
        return wsl.home('HISTORY_WSL_HOME')
    return Path.home()


def _session_path(session_id):
    if session_id in _PATH_CACHE:
        return _PATH_CACHE[session_id]
    try:
        paths = list((_claude_home() / '.claude' / 'projects').glob('*/' + session_id + '.jsonl'))
    except OSError:
        paths = []
    path = paths[0] if paths else None
    _PATH_CACHE[session_id] = path
    return path


def _transcript_usage(path):
    """[(timestamp, used_tokens)] from the transcript tail, cached by file state."""
    try:
        state = path.stat()
    except OSError:
        return []
    key = (state.st_size, state.st_mtime_ns)
    cached = _TRANSCRIPT_CACHE.get(str(path))
    if cached and cached[0] == key:
        return cached[1]
    try:
        start = max(0, state.st_size - 4 * 1024 * 1024)
        with path.open('rb') as source:
            if start:
                source.seek(start)
                source.readline()
            raw = source.read()
    except OSError:
        return []
    records = []
    for line in raw.splitlines():
        try:
            record = json.loads(line)
        except (TypeError, ValueError):
            continue
        if record.get('type') != 'assistant':
            continue
        message = record.get('message') or {}
        numbers = message.get('usage') if isinstance(message, dict) else None
        if not isinstance(numbers, dict):
            continue
        try:
            used = (int(numbers.get('input_tokens') or 0)
                    + int(numbers.get('cache_creation_input_tokens') or 0)
                    + int(numbers.get('cache_read_input_tokens') or 0))
        except (TypeError, ValueError):
            continue
        if used <= 0:
            continue
        moment = None
        stamp = record.get('timestamp')
        if stamp:
            try:
                moment = datetime.fromisoformat(str(stamp).replace('Z', '+00:00'))
                if moment.tzinfo is not None:
                    moment = moment.astimezone(timezone.utc).replace(tzinfo=None)
            except ValueError:
                moment = None
        records.append((moment, used))
    _TRANSCRIPT_CACHE[str(path)] = (key, records)
    return records


def claude_context_remaining(session_id, finished_at, window=1_000_000):
    """Context left for a Claude session, read from its transcript tail.

    Mirrors cc-connect's transcript recovery: the last assistant call's
    input + cache_creation + cache_read is the prompt size for that call.
    """
    if not session_id:
        return ''
    path = _session_path(session_id)
    if path is None:
        return ''
    cutoff = None
    if finished_at:
        try:
            cutoff = datetime.fromisoformat(str(finished_at))
            if cutoff.tzinfo is not None:
                cutoff = cutoff.astimezone(timezone.utc).replace(tzinfo=None)
            else:
                cutoff = cutoff.replace(tzinfo=None)
        except ValueError:
            cutoff = None
    usage = None
    for moment, used in reversed(_transcript_usage(path)):
        if cutoff is not None and moment is not None and moment > cutoff:
            continue
        usage = used
        break
    if usage is None or window <= 0:
        return ''
    left = round((window - usage) / window * 100)
    return str(max(0, min(100, left))) + '%'


def _antigravity_usage(path):
    """[(created_at, used_tokens)] from Antigravity's transcript, cached by state."""
    try:
        state = path.stat()
    except OSError:
        return []
    key = (state.st_size, state.st_mtime_ns)
    cached = _ANTIGRAVITY_CACHE.get(str(path))
    if cached and cached[0] == key:
        return cached[1]
    try:
        start = max(0, state.st_size - 4 * 1024 * 1024)
        with path.open('rb') as source:
            if start:
                source.seek(start)
                source.readline()
            raw = source.read()
    except OSError:
        return []
    records = []
    for line in raw.splitlines():
        try:
            record = json.loads(line)
        except (TypeError, ValueError):
            continue
        if not isinstance(record, dict):
            continue
        try:
            used = (int(record.get('input_tokens') or 0)
                    + int(record.get('cache_read_tokens') or 0)
                    + int(record.get('output_tokens') or 0))
        except (TypeError, ValueError):
            continue
        if used <= 0:
            continue
        moment = None
        stamp = record.get('created_at')
        if stamp:
            try:
                moment = datetime.fromisoformat(str(stamp).replace('Z', '+00:00'))
                if moment.tzinfo is not None:
                    moment = moment.astimezone(timezone.utc).replace(tzinfo=None)
            except ValueError:
                moment = None
        records.append((moment, used))
    _ANTIGRAVITY_CACHE[str(path)] = (key, records)
    return records


def antigravity_context_remaining(conversation_id, finished_at=None, window=1_000_000):
    """Context left for an Antigravity conversation, from its transcript tail."""
    if not conversation_id:
        return ''
    path = (_claude_home() / '.gemini' / 'antigravity-cli' / 'brain' / conversation_id
            / '.system_generated' / 'logs' / 'transcript_full.jsonl')
    if not path.is_file():
        return ''
    cutoff = None
    if finished_at:
        try:
            cutoff = datetime.fromisoformat(str(finished_at))
            if cutoff.tzinfo is not None:
                cutoff = cutoff.astimezone(timezone.utc).replace(tzinfo=None)
            else:
                cutoff = cutoff.replace(tzinfo=None)
        except ValueError:
            cutoff = None
    usage = None
    for moment, used in reversed(_antigravity_usage(path)):
        if cutoff is not None and moment is not None and moment > cutoff:
            continue
        usage = used
        break
    if usage is None or window <= 0:
        return ''
    left = round((window - usage) / window * 100)
    return str(max(0, min(100, left))) + '%'
