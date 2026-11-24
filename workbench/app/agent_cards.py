"""Normalize Feishu raw card JSON into markdown rows for the web agent chat.

The raw history API (card_msg_content_type=raw_card_content) returns cards as
``{"json_card": "<json>", "json_attachment": ..., "card_schema": 1|2}``. Both
schemas flatten to the same element tree: ``body.property.elements`` where each
element is ``{"tag": ..., "property": ...}``. This module walks that tree and
emits plain Markdown the existing marked + DOMPurify pipeline can render.
"""
import datetime as dt
import html
import json
import re
from urllib.parse import quote, urlsplit

# Button labels that cc-connect accepts as chat replies for permission prompts.
REPLYABLE = {'允许', '拒绝', '允许所有'}
_BLOCKISH = {'markdown', 'markdown_v1', 'heading', 'table', 'list', 'code_block', 'blockquote', 'hr',
             'column_set', 'column', 'action', 'note', 'collapsible_panel', 'div'}


def _esc(text):
    return html.escape(str(text or ''), quote=False)


def _code_span(content):
    content = str(content or '')
    fence = '``' if '`' in content else '`'
    return fence + _esc(content) + fence


def _link(prop):
    target = prop.get('url')
    target = target.get('url') if isinstance(target, dict) else target
    target = str(target or '').strip()
    label = _esc(prop.get('content') or target).replace('\\', '\\\\').replace('[', '\\[').replace(']', '\\]')
    try:
        valid = urlsplit(target).scheme.lower() in ('http', 'https', 'mailto')
    except ValueError:
        valid = False
    if not valid:
        return label
    # Angle destinations preserve URLs containing parentheses. Escape markup,
    # whitespace and control characters before passing through Markdown.
    target = quote(target, safe="/:#?&=@[]!$'()*+,;%-._~")
    return '[' + label + '](<' + target + '>)'


def _inline(elements):
    """Render inline children (plain_text / code_span / br) to one markdown string."""
    parts = []
    for el in elements or []:
        if not isinstance(el, dict):
            continue
        tag = el.get('tag')
        prop = el.get('property') or el
        if tag == 'br':
            parts.append('\n')
        elif tag == 'code_span':
            parts.append(_code_span(prop.get('content')))
        elif tag == 'link':
            parts.append(_link(prop))
        elif tag == 'plain_text':
            text = _esc(prop.get('content'))
            attrs = ((prop.get('textStyle') or {}).get('attributes')) or []
            if text.strip():
                if 'bold' in attrs:
                    text = '**' + text + '**'
                if 'italic' in attrs:
                    text = '*' + text + '*'
                if 'underline' in attrs or 'lineThrough' in attrs:
                    text = '~~' + text + '~~'
            parts.append(text)
        elif tag == 'markdown':
            parts.append(str(prop['content']) if 'content' in prop else _mixed(prop.get('elements')))
    return ''.join(parts)


def _list(prop):
    lines = []
    ordered = {}
    for item in prop.get('items') or []:
        if not isinstance(item, dict):
            continue
        text = _inline(item.get('elements')).replace('\n', ' ')
        try:
            level = max(0, int(item.get('level') or 0))
        except (TypeError, ValueError):
            level = 0
        marker = '- ' if (item.get('type') or 'ul') != 'ol' else '1. '
        if marker != '- ':
            ordered[level] = ordered.get(level, 0) + 1
            marker = str(ordered[level]) + '. '
        lines.append('  ' * level + marker + text)
    return '\n'.join(lines)


def _table(prop):
    columns = [c for c in prop.get('columns') or [] if isinstance(c, dict)]
    header = [str(c.get('displayName') or c.get('name') or '') for c in columns]
    rows = []
    for row in prop.get('rows') or []:
        if not isinstance(row, dict):
            continue
        cells = []
        for column in columns:
            cell = row.get(str(column.get('name')))
            data = (cell or {}).get('data') if isinstance(cell, dict) else None
            elements = (data or {}).get('property', {}).get('elements') if isinstance(data, dict) else None
            cells.append(_inline(elements).replace('\n', ' ').replace('|', '\\|'))
        rows.append(cells)
    if not header:
        return ''
    out = ['| ' + ' | '.join(header) + ' |',
           '| ' + ' | '.join('---' for _ in header) + ' |']
    out += ['| ' + ' | '.join(cells) + ' |' for cells in rows]
    return '\n'.join(out)


def _code_block(prop):
    lines = []
    for line in prop.get('contents') or []:
        if isinstance(line, dict):
            lines.append(''.join(str(p.get('content') or '') for p in line.get('contents') or []
                                 if isinstance(p, dict)))
    lang = str(prop.get('language') or '')
    if lang in ('plain_text', 'plaintext', 'text', 'none'):
        lang = ''
    return '```' + lang + '\n' + '\n'.join(lines) + '\n```'


def _element(el):
    tag = el.get('tag')
    prop = el.get('property') or el
    if tag in ('markdown', 'markdown_v1'):
        if isinstance(prop.get('content'), str):
            return prop['content']
        return _mixed(prop.get('elements'))
    if tag == 'heading':
        text = _inline(prop.get('elements'))
        if not text.strip():
            return ''
        try:
            level = min(6, max(1, int(prop.get('level') or 5)))
        except (TypeError, ValueError):
            level = 5
        return '#' * level + ' ' + text
    if tag == 'code_block':
        return _code_block(prop)
    if tag == 'blockquote':
        inner = _blocks(prop.get('elements'))
        return '\n'.join('> ' + line for line in inner.split('\n'))
    if tag == 'list':
        return _list(prop)
    if tag == 'table':
        return _table(prop)
    if tag == 'hr':
        return '---'
    if tag == 'div':
        text = prop.get('text')
        content = ((text.get('property') or text).get('content')) if isinstance(text, dict) else ''
        return '*' + _esc(content) + '*' if str(content).strip() else ''
    if tag == 'column_set':
        return _blocks(prop.get('columns') or prop.get('elements'))
    if tag in ('column', 'action', 'note', 'collapsible_panel'):
        return _mixed(prop.get('elements') or prop.get('actions'))
    return ''


def _mixed(elements):
    """A markdown block mixes inline runs with occasional block children."""
    runs, buf = [], []

    def flush():
        if buf:
            runs.append(_inline(buf))
            buf.clear()

    for el in elements or []:
        if isinstance(el, dict) and el.get('tag') in _BLOCKISH:
            flush()
            runs.append(_element(el))
        else:
            buf.append(el)
    flush()
    return '\n\n'.join(run for run in runs if run.strip())


def _blocks(elements):
    return '\n\n'.join(filter(None, (_element(el) for el in elements or []
                                     if isinstance(el, dict))))


def _collect_buttons(elements, out):
    for el in elements or []:
        if not isinstance(el, dict):
            continue
        prop = el.get('property') or el
        if el.get('tag') == 'button':
            text = prop.get('text') or {}
            label = str((text.get('property') or text).get('content') or '').strip() if isinstance(text, dict) else ''
            if label:
                clean = re.sub(r'\s*[（(][^（）()]*[)）]\s*$', '', label).strip()
                out.append({'label': clean or label, 'raw': label,
                            'kind': prop.get('type') or 'default',
                            'disabled': prop.get('disabled') is True,
                            'replyable': clean in REPLYABLE})
        for key in ('elements', 'actions', 'items', 'columns'):
            _collect_buttons(prop.get(key), out)


def normalize_card(content):
    """Parse the interactive message content string into a renderable dict."""
    try:
        outer = json.loads(content) if isinstance(content, str) else content
    except (TypeError, ValueError):
        return None
    if not isinstance(outer, dict):
        return None
    raw = outer.get('json_card') if isinstance(outer.get('json_card'), (str, dict)) else None
    raw = raw if raw is not None else outer.get('card')
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return None
    if raw is None and any(k in outer for k in ('schema', 'elements', 'header', 'body')):
        raw = outer
    if not isinstance(raw, dict):
        return None
    header = raw.get('header') or raw.get('card_header') or {}
    hprop = (header.get('property') or header) if isinstance(header, dict) else {}
    title_el = hprop.get('title') or {}
    title = str((title_el.get('property') or title_el).get('content') or '') if isinstance(title_el, dict) else ''
    body = raw.get('body')
    if isinstance(body, dict):
        elements = (body.get('property') or {}).get('elements') or body.get('elements')
    elif isinstance(body, list):
        elements = body
    else:
        elements = raw.get('elements') or []
    buttons = []
    _collect_buttons(elements, buttons)
    return {'title': title, 'color': str(hprop.get('template') or ''),
            'markdown': _blocks(elements).strip(), 'buttons': buttons[:6]}


def _fmt_time(value):
    try:
        stamp = int(str(value)) / 1000
        if stamp <= 0:
            return ''
        return dt.datetime.fromtimestamp(stamp, dt.timezone(dt.timedelta(hours=8))).strftime('%m-%d %H:%M')
    except (TypeError, ValueError, OSError, OverflowError):
        return ''


def normalize_message(item):
    """Turn one raw history-API message item into a timeline row."""
    if not isinstance(item, dict):
        return None
    sender = item.get('sender') or {}
    try:
        created_ms = int(item.get('create_time') or 0)
    except (ValueError, TypeError):
        created_ms = 0
    try:
        updated_ms = int(item.get('update_time') or 0) or created_ms
    except (ValueError, TypeError):
        updated_ms = created_ms
    row = {'id': str(item.get('message_id') or ''),
           'created_ms': created_ms,
           'updated_ms': updated_ms,
           'time': _fmt_time(item.get('create_time')),
           'update_time': _fmt_time(item.get('update_time')),
           'sender': 'user' if sender.get('sender_type') == 'user' else 'bot',
           'parent': str(item.get('parent_id') or '')}
    msg_type = item.get('msg_type')
    content = (item.get('body') or {}).get('content') or ''
    if msg_type == 'text':
        row['type'] = 'text'
        try:
            row['text'] = str(json.loads(content).get('text') or '')
        except (TypeError, ValueError):
            row['text'] = str(content)
    elif msg_type == 'post':
        row['type'] = 'card'
        try:
            post = json.loads(content)
            post = post if 'content' in post else next(iter(post.values()), {})
            lines = [''.join(str(el.get('text') or el.get('content') or '') for el in line if isinstance(el, dict)) for line in post.get('content', [])]
            images = [str(el['image_key']) for line in post.get('content', []) for el in line
                      if isinstance(el, dict) and el.get('tag') == 'img' and el.get('image_key')]
            text = '\n'.join(lines).strip('\n')
            if images and row['sender'] == 'user' and not post.get('title'):
                # A photo with a caption the user sent from the web or Feishu.
                row['type'] = 'text'
                row['text'] = text
            else:
                row['card'] = {'title': str(post.get('title') or ''), 'markdown': text, 'buttons': []}
            if images:
                row['images'] = images
        except (TypeError, ValueError, AttributeError):
            row['type'] = 'unsupported'
            row['text'] = '该消息请在飞书中查看'
    elif msg_type == 'image':
        row['type'] = 'text'
        row['text'] = ''
        try:
            key = json.loads(content).get('image_key')
        except (TypeError, ValueError, AttributeError):
            key = None
        if key:
            row['images'] = [str(key)]
        else:
            row['type'] = 'unsupported'
            row['text'] = '图片请到飞书中查看'
    elif msg_type == 'interactive':
        row['type'] = 'card'
        row['card'] = normalize_card(content)
        if row['card'] is None:
            row['type'] = 'unsupported'
            row['text'] = '卡片内容暂无法在网页显示，请到飞书中查看'
    else:
        row['type'] = 'unsupported'
        row['text'] = '[' + str(msg_type or '未知') + '] 消息请到飞书中查看'
    return row
