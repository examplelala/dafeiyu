"""Long-term memory entries shared by the desktop pet and the workbench.

The old three fields (name/user_name/notes) stay untouched; imported memories
live in ``entries`` so one import can never overwrite the user's own wording.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import os
from pathlib import Path
import re
import threading

if __package__:
    from .common import DEFAULT_MEMORY, read_json, write_json
else:
    from common import DEFAULT_MEMORY, read_json, write_json


def _path():
    # Read DATA at call time so tests can patch companion.common.DATA.
    if __package__:
        from . import common
    else:
        import common
    return common.DATA / 'memory.json'

CATEGORIES = {
    'profile': '个人',
    'preference': '偏好',
    'project': '项目',
    'person': '人物',
    'job': '求职',
    'reference': '参考',
    'feedback': '协作',
    'rule': '规则',
    'other': '其他',
}
CATEGORY_ORDER = tuple(CATEGORIES)
DEFAULT_CATEGORY = 'other'
MAX_TEXT = 8000
MAX_TITLE = 120

MEMORY_BUDGET = int(os.environ.get('FISH_MEMORY_BUDGET', '100000'))
SYSTEM_BUDGET = int(os.environ.get('FISH_SYSTEM_BUDGET', '120000'))
TRANSCRIPT_BUDGET = int(os.environ.get('FISH_TRANSCRIPT_BUDGET', '120000'))

_SECRET_PATTERNS = (
    (re.compile(r'(?i)(Bearer\s+)[A-Za-z0-9._~+/=-]{12,}'), r'\1[已隐藏]'),
    (re.compile(r'(?i)((?:api[_-]?key|access[_-]?token|refresh[_-]?token|authorization|app[_-]?secret|'
                r'client[_-]?secret|password|passwd)\s*["\']?\s*[:=]\s*["\']?)[^\s"\',}]{8,}'), r'\1[已隐藏]'),
    (re.compile(r'(?i)\b(sk-[A-Za-z0-9_-]{12,}|xox[bap]-[A-Za-z0-9-]{10,}|gh[pousr]_[A-Za-z0-9]{16,}|'
                r'glpat-[A-Za-z0-9_-]{16,})\b'), '[已隐藏密钥]'),
)


# Serialize read-modify-write inside this process: a chat turn and an import
# must not overwrite each other's entries. write_json only locks the final write.
_WRITE_LOCK = threading.RLock()


def _now():
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).isoformat(timespec='seconds')


def _display(text):
    return ' '.join(str(text or '').replace('\r', ' ').split())


def redact(text, limit=MAX_TEXT):
    """Hide credentials while keeping IDs that only serve as local navigation."""
    value = str(text or '')
    value = re.sub(r'<(?:think|thinking)>.*?</(?:think|thinking)>', '', value, flags=re.S | re.I)
    for pattern, replacement in _SECRET_PATTERNS:
        value = pattern.sub(replacement, value)
    value = value.strip()
    if limit and len(value) > limit:
        value = value[:limit] + '\n[内容过长，已截断]'
    return value


def _digest(category, text):
    return hashlib.sha256((category + '\n' + _display(text)).encode()).hexdigest()


def normalize_entry(value):
    """Return a storable entry or None when the row is unusable."""
    if isinstance(value, str):
        value = {'text': value}
    if not isinstance(value, dict):
        return None
    category = value.get('category') if value.get('category') in CATEGORIES else DEFAULT_CATEGORY
    text = redact(value.get('text') or value.get('body') or '')
    if not text:
        return None
    title = _display(redact(value.get('title') or text, 0))[:MAX_TITLE]
    digest = _digest(category, text)
    identity = value.get('id') if isinstance(value.get('id'), str) and value.get('id') else digest[:24]
    return {
        'id': identity,
        'category': category,
        'title': title,
        'text': text,
        'source': _display(value.get('source'))[:80],
        'source_path': str(value.get('source_path') or '')[:500],
        'updated_at': str(value.get('updated_at') or _now())[:32],
        'pinned': bool(value.get('pinned')),
        'digest': digest,
    }


def _clean_entries(rows):
    result, seen = [], set()
    for row in rows if isinstance(rows, list) else []:
        entry = normalize_entry(row)
        if entry and entry['digest'] not in seen:
            seen.add(entry['digest'])
            result.append(entry)
    return result


def load():
    raw = read_json(_path(), {}) or {}
    if not isinstance(raw, dict):
        raw = {}
    result = {key: (raw.get(key) if isinstance(raw.get(key), str) else default)
              for key, default in DEFAULT_MEMORY.items()}
    result['entries'] = _clean_entries(raw.get('entries'))
    return result


def save_identity(value):
    """Save the three user-editable fields without touching imported entries."""
    if not isinstance(value, dict) or set(value) - set(DEFAULT_MEMORY):
        raise ValueError('仅支持名字、称呼和长期记忆')
    with _WRITE_LOCK:
        result = load()
        result.update({key: value[key] for key in value if key in DEFAULT_MEMORY})
        for key, limit in (('name', 30), ('user_name', 30), ('notes', 6000)):
            if not isinstance(result[key], str) or len(result[key]) > limit:
                raise ValueError('记忆内容格式或长度不合适')
            if key != 'notes' and not result[key].strip():
                raise ValueError('记忆内容格式或长度不合适')
        if not isinstance(result.get('entries'), list):
            result['entries'] = []
        write_json(_path(), result)
        return result


def save_entries(rows, replace=False, update=False):
    """Merge imported rows.

    ``replace`` refreshes only entries from the source files being imported, so
    memories the pet learned in conversation are never wiped by a re-import.
    ``update`` rewrites the body of an existing source file/title pair when its
    text changed, instead of appending a second copy.
    """
    inputs = list(rows) if isinstance(rows, list) else []
    with _WRITE_LOCK:
        current = load()
        additions = _clean_entries(inputs)
        imported_sources = {(entry['source'], entry['source_path']) for entry in additions}
        existing = [entry for entry in current['entries']
                    if not (replace and (entry['source'], entry['source_path']) in imported_sources)]
        known = {entry['digest'] for entry in existing}
        by_key = {(entry['source'], entry['source_path'], entry['title']): entry
                  for entry in existing}
        added, updated = [], []
        for entry in additions:
            if entry['digest'] in known:
                continue
            key = (entry['source'], entry['source_path'], entry['title'])
            if update and key in by_key:
                target = by_key[key]
                target.update({'category': entry['category'], 'text': entry['text'],
                               'updated_at': entry['updated_at'], 'digest': entry['digest']})
                known.add(entry['digest'])
                updated.append(target)
                continue
            existing.append(entry)
            added.append(entry)
            known.add(entry['digest'])
        current['entries'] = _clean_entries(existing)
        write_json(_path(), current)
    return {'added': len(added), 'updated': len(updated),
            'skipped': max(0, len(inputs) - len(added) - len(updated)),
            'total': len(current['entries']), 'entries': added}


def remove_entries(identities):
    """Remove entries by id or digest; returns the removed rows."""
    targets = set(identities or [])
    with _WRITE_LOCK:
        current = load()
        kept = [entry for entry in current['entries']
                if entry['id'] not in targets and entry['digest'] not in targets]
        removed = [entry for entry in current['entries'] if entry not in kept]
        current['entries'] = kept
        write_json(_path(), current)
    return removed


def render_entries(entries=None, budget=None):
    """Render entries as prompt material, pinned first, newest first within groups."""
    entries = _clean_entries(entries) if entries is not None else load()['entries']
    if not entries:
        return ''
    budget = MEMORY_BUDGET if budget is None else max(200, int(budget))
    ordered = ([entry for entry in entries if entry['pinned']]
               + sorted((entry for entry in entries if not entry['pinned']),
                        key=lambda entry: entry['updated_at'], reverse=True))
    blocks, used, omitted = [], 0, 0
    for entry in ordered:
        source = ' · 来源：' + entry['source'] if entry['source'] else ''
        block = '【%s】%s\n%s%s' % (CATEGORIES[entry['category']], entry['title'], entry['text'], source)
        if used + len(block) + 2 > budget:
            omitted += 1
            continue
        blocks.append(block)
        used += len(block) + 2
    if omitted:
        blocks.append('[另有 %d 条记忆因上下文预算未注入。]' % omitted)
    return '\n\n'.join(blocks)


def summary(limit=20):
    """Small, non-secret listing for the workbench memory dialog."""
    entries = load()['entries']
    counts = {}
    for entry in entries:
        counts[entry['category']] = counts.get(entry['category'], 0) + 1
    recent = sorted(entries, key=lambda entry: entry['updated_at'], reverse=True)[:limit]
    return {
        'count': len(entries),
        'categories': [{'key': key, 'label': CATEGORIES[key], 'count': counts.get(key, 0)}
                       for key in CATEGORY_ORDER if counts.get(key)],
        'recent': [{'id': entry['id'], 'category': entry['category'],
                    'category_label': CATEGORIES[entry['category']], 'title': entry['title'],
                    'source': entry['source'], 'updated_at': entry['updated_at']}
                   for entry in recent],
    }
