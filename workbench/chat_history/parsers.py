"""Normalize public conversation text/tool evidence; omit reasoning and host prompts."""
import datetime as dt
import hashlib
import json
import re

TZ = dt.timezone(dt.timedelta(hours=8))
MAX_TEXT = 30000


def timestamp(value, fallback=0):
    try:
        if isinstance(value, (float, int)):
            return value / 1000 if value > 10**11 else value
        parsed = dt.datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return parsed.replace(tzinfo=TZ).timestamp() if parsed.tzinfo is None else parsed.timestamp()
    except (ValueError, TypeError, OverflowError):
        return fallback


def iso(value):
    return dt.datetime.fromtimestamp(value, TZ).isoformat(timespec='seconds') if value else ''


def text_content(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return '\n'.join(str(b.get('text', '')) for b in content if isinstance(b, dict)
                         and b.get('type') in ('text', 'input_text', 'output_text'))
    return ''


def clean(text):
    # Never display embedded private reasoning, including old gateway wrappers.
    text = re.sub(r'<(?:think|thinking)>.*?</(?:think|thinking)>', '', str(text), flags=re.S | re.I)
    text = re.sub(r'(?i)(Bearer\s+)[A-Za-z0-9._~+/=-]{16,}', r'\1[已隐藏]', text)
    text = re.sub(r'(?i)((?:api[_-]?key|access[_-]?token|authorization|app_secret)\s*["\x27]?\s*[:=]\s*["\x27]?)[^\s"\x27,}]{12,}', r'\1[已隐藏]', text)
    text = text.strip()
    return text if len(text) <= MAX_TEXT else text[:MAX_TEXT] + '\n\n[此条记录过长，仅展示前 30000 字，完整原文保留在来源文件中。]'


def message(role, text, at, kind='text', name='', key=''):
    text = clean(text)
    if not text:
        return None
    if role == 'user' and ('<environment_context>' in text and text.startswith('# AGENTS.md instructions')
                           or text.startswith('<external_codex_apps_open_page>')):
        return None
    stamp = timestamp(at)
    identity = key or hashlib.sha256(json.dumps([role, kind, at, text, name], ensure_ascii=False).encode()).hexdigest()
    return {'event_id': identity, 'role': role, 'kind': kind, 'text': text, 'stamp': stamp, 'name': name}


def parse_codex(row, meta):
    payload = row.get('payload') or {}
    if not isinstance(payload, dict):
        return []
    typ = row.get('type')
    if typ == 'session_meta':
        meta.update(native_id=payload.get('id') or payload.get('session_id') or meta['native_id'],
                    cwd=payload.get('cwd') or '', provider=payload.get('model_provider') or '',
                    origin=payload.get('originator') or '')
    elif typ == 'turn_context':
        meta.update(model=payload.get('model') or meta.get('model', ''), cwd=payload.get('cwd') or meta.get('cwd', ''))
    elif typ == 'event_msg' and payload.get('type') in ('thread_name_updated', 'session_renamed'):
        meta['title'] = payload.get('name') or payload.get('title') or meta.get('title', '')
    elif typ == 'response_item':
        kind, at = payload.get('type'), row.get('timestamp')
        if kind == 'message' and payload.get('role') in ('user', 'assistant') and payload.get('channel') not in ('analysis', 'reasoning'):
            item = message(payload['role'], text_content(payload.get('content')), at)
            return [item] if item else []
        if kind in ('function_call', 'custom_tool_call'):
            args = payload.get('arguments') or payload.get('input') or ''
            item = message('tool', args if isinstance(args, str) else json.dumps(args, ensure_ascii=False), at,
                           'tool_call', str(payload.get('name') or '工具'), 'call:' + str(payload.get('call_id') or payload.get('id') or at))
            return [item] if item else []
        if kind in ('function_call_output', 'custom_tool_call_output'):
            content = payload.get('output')
            text = text_content(content) if isinstance(content, list) else str(content or '')
            item = message('tool', text, at, 'tool_result', '工具结果', 'result:' + str(payload.get('call_id') or payload.get('id') or at))
            return [item] if item else []
    return []


def parse_claude(row, meta):
    if row.get('isSidechain'):
        return []
    if row.get('cwd'):
        meta['cwd'] = row['cwd']
    if row.get('sessionId'):
        meta['native_id'] = row['sessionId']
    title_fields = {'summary': ('summary', 10), 'ai-title': ('aiTitle', 20),
                    'custom-title': ('customTitle', 30)}
    title_field, priority = title_fields.get(row.get('type'), ('', 0))
    if title_field and row.get(title_field) and priority >= meta.get('title_priority', 0):
        meta['title'] = clean(row[title_field])[:180]
        meta['title_priority'] = priority
    msg = row.get('message') or {}
    if not isinstance(msg, dict) or msg.get('role') not in ('user', 'assistant'):
        return []
    if msg.get('model'):
        meta['model'] = msg['model']
    content, role, at = msg.get('content'), msg['role'], row.get('timestamp')
    items = []
    text = text_content(content)
    if text:
        items.append(message(role, text, at))
    if isinstance(content, list):
        for block in content:
            if not isinstance(block, dict):
                continue
            if block.get('type') == 'tool_use':
                items.append(message('tool', json.dumps(block.get('input') or {}, ensure_ascii=False), at,
                                     'tool_call', str(block.get('name') or '工具'), 'call:' + str(block.get('id') or row.get('uuid'))))
            elif block.get('type') == 'tool_result':
                body = block.get('content') or ''
                items.append(message('tool', body if isinstance(body, str) else text_content(body), at,
                                     'tool_result', '工具结果', 'result:' + str(block.get('tool_use_id') or row.get('uuid'))))
    return [item for item in items if item]


def parse_fish(data):
    for entry, pets in data.items():
        if not isinstance(pets, dict):
            continue
        for pet, record in pets.items():
            if not isinstance(record, dict) or not isinstance(record.get('messages'), list):
                continue
            meta = {'native_id': 'fish:' + entry + ':' + pet, 'role': '小鱼', 'title': '和小鱼的对话', 'origin': 'fish'}
            rows = []
            for row in record['messages']:
                if not isinstance(row, dict) or row.get('role') not in ('user', 'assistant'):
                    continue
                item = message(row['role'], text_content(row.get('content')), row.get('ts'))
                if item:
                    rows.append(item)
            yield entry + ':' + pet, meta, rows
