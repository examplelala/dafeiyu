"""One-call MCP client for Fish tools.

The local Feishu and Xiaohongshu MCP servers answer JSON-RPC over HTTP.
Feishu streams SSE; Xiaohongshu returns plain JSON. Everything is normalized
to ``{'ok': True, 'data': ...}`` or ``{'error': '...'}`` so tool handlers never
need to know which server they are talking to.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from core import wsl as _wsl
from core.application.chat import remaining_tool_seconds
from chat_history.parsers import clean

FEISHU = os.environ.get('FISH_FEISHU_MCP', 'http://127.0.0.1:3333/mcp')
XHS = os.environ.get('FISH_XHS_MCP', 'http://127.0.0.1:18060/mcp')
MEITUAN = os.environ.get('FISH_MEITUAN_MCP', 'http://127.0.0.1:18080/mcp')
BRIDGE = Path(__file__).with_name('mcp_bridge.py')
MAX_OUTPUT = 12000

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_LOCKS = {FEISHU: threading.Lock(), XHS: threading.Lock(), MEITUAN: threading.Lock()}
_ID = 0
_ID_LOCK = threading.Lock()


def _next_id():
    global _ID
    with _ID_LOCK:
        _ID += 1
        return _ID


def _budget(timeout):
    left = remaining_tool_seconds()
    if left is None:
        return timeout
    return min(timeout, max(0, left))


def _decode(raw):
    text = raw.decode('utf-8', 'replace')
    if 'data:' in text and (text.lstrip().startswith('event:') or '\ndata:' in text):
        payloads = [line[5:].strip() for line in text.splitlines() if line.startswith('data:')]
        text = payloads[-1] if payloads else ''
    return json.loads(text)


def _call_direct(endpoint, name, arguments, timeout):
    body = {'jsonrpc': '2.0', 'id': _next_id(), 'method': 'tools/call',
            'params': {'name': name, 'arguments': arguments}}
    request = urllib.request.Request(
        endpoint,
        data=json.dumps(body, ensure_ascii=False).encode(),
        headers={'Content-Type': 'application/json',
                 'Accept': 'application/json, text/event-stream'},
        method='POST')
    with _OPENER.open(request, timeout=timeout) as response:
        return _decode(response.read(4 * 1024 * 1024))


def _wsl_path(path):
    """Translate a Windows drive path to its default WSL mount path."""
    import ntpath
    drive, tail = ntpath.splitdrive(str(path))
    drive = drive.rstrip(':').lower()
    if not drive:
        return str(path).replace('\\', '/')
    return '/mnt/' + drive + tail.replace('\\', '/')


def _bridge(endpoint, name, arguments, timeout):
    payload = json.dumps({'endpoint': endpoint, 'name': name,
                          'arguments': arguments, 'timeout': timeout}, ensure_ascii=False)
    try:
        proc = subprocess.run(
            _wsl.command(['python3', _wsl_path(BRIDGE)]),
            input=payload, capture_output=True, text=True, encoding='utf-8',
            errors='replace', timeout=timeout + 8,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
    except subprocess.TimeoutExpired:
        raise TimeoutError('bridge timeout') from None
    if proc.returncode:
        raise RuntimeError((proc.stderr or '').strip()[-800:] or 'MCP bridge failed')
    try:
        return json.loads((proc.stdout or '').strip())
    except json.JSONDecodeError:
        raise RuntimeError('MCP bridge returned invalid JSON') from None


def _dispatch(endpoint, name, arguments, timeout):
    # The Meituan/Dianping MCP drives a Windows Chrome, so it listens on the
    # Windows side; Windows workbench talks to it directly instead of bridging.
    if endpoint == MEITUAN and os.name == 'nt':
        # The server queues each browser separately and counts queue wait in
        # its deadline. A second client lock would hide that wait from it.
        return _call_direct(endpoint, name, arguments, timeout)
    if _wsl.on_windows():
        return _bridge(endpoint, name, arguments, timeout)
    lock = _LOCKS.setdefault(endpoint, threading.Lock())
    started = time.monotonic()
    if not lock.acquire(timeout=timeout):
        raise TimeoutError('MCP queue timeout')
    try:
        left = timeout - (time.monotonic() - started)
        if left <= 0:
            raise TimeoutError('MCP queue timeout')
        return _call_direct(endpoint, name, arguments, left)
    finally:
        lock.release()


def _error_text(text):
    try:
        detail = json.loads(text)
    except (TypeError, ValueError):
        return text or '外部服务返回错误'
    if not isinstance(detail, dict):
        return text or '外部服务返回错误'
    message = str(detail.get('msg') or detail.get('message') or text)
    error = detail.get('error')
    if isinstance(error, dict):
        violations = error.get('field_violations')
        if isinstance(violations, list) and violations:
            message += '：' + '；'.join(
                '%s %s' % (item.get('field', ''), item.get('description', ''))
                for item in violations if isinstance(item, dict))
    return message


def _normalize(payload):
    error = payload.get('error')
    if isinstance(error, dict):
        result = {'error': str(error.get('message') or error) or '外部服务返回错误'}
        detail = error.get('data')
        if isinstance(detail, dict) and isinstance(detail.get('error_code'), str):
            result['error_code'] = detail['error_code']
            result['details'] = detail
        return result
    if error:
        return {'error': str(error)}
    result = payload.get('result') or {}
    content = result.get('content')
    if isinstance(content, list):
        texts = [item.get('text') for item in content
                 if isinstance(item, dict) and item.get('type') == 'text' and item.get('text')]
        text = '\n'.join(texts)
        if result.get('isError'):
            return {'error': _error_text(text)}
        if not text:
            return {'ok': True, 'data': {}}
        try:
            data = json.loads(text)
        except (TypeError, ValueError):
            data = {'text': text}
        if isinstance(data, dict) and set(data) <= {'ok', 'data', 'error', 'message'}:
            if data.get('ok') is False or data.get('error'):
                return {'error': str(data.get('error') or data.get('message')
                                     or '外部服务返回错误')}
            if 'data' in data:
                data = data['data']
        return {'ok': True, 'data': data}
    return {'ok': True, 'data': result}


def _clean(value):
    if isinstance(value, str):
        return clean(value)
    if isinstance(value, list):
        return [_clean(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _clean(item) for key, item in value.items()}
    return value


def _cap(value, limit):
    if isinstance(value, str):
        return value if len(value) <= limit else value[:limit] + '…（已截断，原文 %d 字）' % len(value)
    if isinstance(value, list):
        return [_cap(item, limit) for item in value[:200]]
    if isinstance(value, dict):
        return {key: _cap(item, limit) for key, item in value.items()}
    return value


def _limit(result):
    cleaned = {key: _cap(_clean(value), MAX_OUTPUT) for key, value in result.items()}
    if len(json.dumps(cleaned, ensure_ascii=False)) <= MAX_OUTPUT + 2000:
        return cleaned
    return {'ok': True, 'data': {'text': _cap(json.dumps(cleaned, ensure_ascii=False), MAX_OUTPUT)}}


def limit_result(result):
    """Apply the shared cleaning/truncation policy to any tool result."""
    return _limit(result)


def _unavailable(endpoint, exc):
    if endpoint == FEISHU:
        return '飞书服务未启动或未连接：' + str(exc)
    if endpoint == XHS:
        return '小红书服务未启动或未连接：' + str(exc)
    return '外部服务未启动或未连接：' + str(exc)


def call_tool(endpoint, name, arguments, timeout=25, raw=False):
    """Call one MCP tool and always return a dict.

    ``raw=True`` skips the size cap so callers can project a large result
    down to the fields they actually need before applying ``limit_result``.
    """
    budget = _budget(timeout)
    if budget is not None and budget <= 0:
        return {'error': '本轮时间已耗尽，此操作未执行'}
    args = dict(arguments or {})
    if endpoint == MEITUAN:
        if budget < 0.3:
            return {'error': '本轮剩余时间不足，查询未执行', 'error_code': 'timeout'}
        args['_timeout_ms'] = min(60000, int((budget - 0.15) * 1000))
    if endpoint == FEISHU:
        args.setdefault('useUAT', True)
    try:
        payload = _dispatch(endpoint, name, args, budget or timeout)
    except (socket.timeout, TimeoutError):
        return {'error': '外部服务响应超时，结果未确认'}
    except urllib.error.HTTPError as exc:
        return {'error': '外部服务返回 HTTP %s，结果未确认' % exc.code}
    except (urllib.error.URLError, ConnectionError, RuntimeError) as exc:
        return {'error': _unavailable(endpoint, exc)}
    except json.JSONDecodeError:
        return {'error': '外部服务返回了无法解析的内容'}
    result = _normalize(payload)
    return _clean(result) if raw else _limit(result)
