"""Bridge the web workbench to cc-connect agents (白龙 / 大小姐) over Feishu.

Sessions come from the cc-connect session store (read-only); messages come
from the Feishu history API with raw card content; sending goes through
lark-cli as the user, so cc-connect sees a normal chat message. No new
service: everything runs inside the workbench server process.
"""
import datetime as dt
import glob
import json
import os
import shlex
import subprocess
import threading
import time
from pathlib import Path

from core.channels.feishu import envelope_from
from . import agent_cards

AGENTS = {
    'bailong': {'name': '白龙', 'project': 'codex-deepseek',
                'chat_id': 'oc_f55d6d76154d2087089e49a730408884'},
    'daxiaojie': {'name': '大小姐', 'project': 'daxiaojie',
                  'chat_id': 'oc_c536264a83a306779a5e5bef1fabe75f'},
}

SCOPE_HINT = ('以你的身份发消息需要一次性授权：在 WSL 里运行 '
              'lark-cli auth login --scope "im:message.send_as_user"，完成后即可发送。')

_CACHE_TTL = 3.0
_cache = {}
_lock = threading.Lock()


def agent(agent_id):
    info = AGENTS.get(agent_id) if isinstance(agent_id, str) else None
    if not info:
        raise ValueError('未知的助手')
    return info


def list_agents():
    return [{'id': key, 'name': info['name'], 'avatar_url': '/api/agents/'+key+'/avatar'}
            for key, info in AGENTS.items()]


def _sessions_dir():
    if os.name == 'nt':
        distro = os.environ.get('REMINDER_WSL_DISTRO', 'Ubuntu')
        user = os.environ.get('REMINDER_WSL_USER', 'karl')
        home = Path(os.environ.get('AGENT_WSL_HOME', rf'\\wsl.localhost\{distro}\home\{user}'))
        return home / '.cc-connect' / 'sessions'
    return Path.home() / '.cc-connect' / 'sessions'


def _read_store(project, chat_id):
    """Freshest non-remote session store of this project covering our chat."""
    ranked = []
    for name in glob.glob(str(_sessions_dir() / (project + '*.json'))):
        if name.endswith('.remote.json'):
            continue
        try:
            data = json.loads(Path(name).read_text(encoding='utf-8'))
            mtime = Path(name).stat().st_mtime
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        keys = list((data.get('user_sessions') or {}).keys())
        hit = any(k.startswith('feishu:' + chat_id + ':') for k in keys)
        ranked.append((hit, mtime, data))
    ranked.sort(key=lambda row: (row[0], row[1]), reverse=True)
    return ranked[0][2] if ranked else None


def _user_key(data, chat_id):
    return next((k for k in (data.get('user_sessions') or {})
                 if k.startswith('feishu:' + chat_id + ':')), '')


def sessions(agent_id):
    info = agent(agent_id)
    data = _read_store(info['project'], info['chat_id'])
    if data is None:
        return {'sessions': [], 'active': '', 'available': False}
    key = _user_key(data, info['chat_id'])
    ids = (data.get('user_sessions') or {}).get(key) or []
    active = (data.get('active_session') or {}).get(key) or ''
    rows = []
    for sid in ids:
        sess = (data.get('sessions') or {}).get(sid)
        if not isinstance(sess, dict):
            continue
        agent_sid = str(sess.get('agent_session_id') or '')
        if not agent_sid and sess.get('past_agent_session_ids'):
            agent_sid = str(sess['past_agent_session_ids'][-1])
        rows.append({'id': sid,
                     'name': str(sess.get('name') or '').strip() or ('会话 ' + sid),
                     'agent_session_id': agent_sid,
                     'messages': len(sess.get('history') or []),
                     'updated': str(sess.get('updated_at') or '')[:16].replace('T', ' '),
                     'active': sid == active})
    rows.sort(key=lambda row: row['updated'], reverse=True)
    return {'sessions': rows, 'active': active, 'available': True}


def state(agent_id):
    info = agent(agent_id)
    result = {'id': agent_id, 'name': info['name'], 'chat_id': info['chat_id'],
              'open_url': 'https://applink.feishu.cn/client/chat/open?openChatId=' + info['chat_id']}
    result.update(sessions(agent_id))
    return result


def _cli(args, timeout=45, run=None):
    command = ['lark-cli', *args]
    if os.name == 'nt':
        command = ['wsl.exe', '-d', 'Ubuntu', '-u', 'karl', '--exec', 'bash', '-lc',
                   'exec ' + shlex.join(command)]
    kwargs = {'capture_output': True, 'text': True, 'encoding': 'utf-8',
              'errors': 'replace', 'timeout': timeout,
              'env': os.environ | {'LARKSUITE_CLI_NO_UPDATE_NOTIFIER': '1',
                                   'LARKSUITE_CLI_NO_SKILLS_NOTIFIER': '1'}}
    if os.name == 'nt':
        kwargs['creationflags'] = subprocess.CREATE_NO_WINDOW
    try:
        return (run or subprocess.run)(command, **kwargs)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError('飞书请求超时，请稍后重试') from exc


def _envelope(result):
    try:
        return envelope_from(result.stdout, result.stderr)
    except RuntimeError as exc:
        raise RuntimeError('lark-cli 响应无法解析，请稍后重试') from exc


def _error_text(envelope):
    return json.dumps(envelope.get('error') or envelope.get('_notice') or {}, ensure_ascii=False)[:300]


def messages(agent_id, limit=50, run=None):
    info = agent(agent_id)
    try:
        limit = min(max(1, int(limit)), 50)
    except (TypeError, ValueError):
        limit = 50
    with _lock:
        hit = _cache.get(agent_id)
        if hit and time.monotonic() - hit[0] < _CACHE_TTL:
            return hit[1]
    params = json.dumps({'container_id_type': 'chat', 'container_id': info['chat_id'],
                         'sort_type': 'ByCreateTimeDesc', 'page_size': limit,
                         'card_msg_content_type': 'raw_card_content'})
    result = _cli(['api', 'GET', '/open-apis/im/v1/messages', '--params', params, '--json'], run=run)
    envelope = _envelope(result)
    if result.returncode or envelope.get('ok') is not True:
        raise RuntimeError('飞书消息读取失败：' + _error_text(envelope))
    items = ((envelope.get('data') or {}).get('items')) or []
    items = sorted((item for item in items if isinstance(item, dict)),
                   key=lambda item: str(item.get('create_time') or '0'))
    rows = [row for row in (agent_cards.normalize_message(item) for item in items) if row]
    payload = {'messages': rows, 'chat_id': info['chat_id'], 'fetched_at': dt.datetime.now().isoformat(timespec='seconds')}
    with _lock:
        _cache[agent_id] = (time.monotonic(), payload)
    return payload


def send(agent_id, text, run=None):
    info = agent(agent_id)
    if not isinstance(text, str) or not text.strip():
        raise ValueError('消息内容为空')
    text = text.strip()
    if len(text) > 1800:
        raise ValueError('消息过长，请拆分后发送')
    result = _cli(['im', '+messages-send', '--as', 'user', '--chat-id', info['chat_id'],
                   '--text', text, '--json'], run=run)
    envelope = _envelope(result)
    if result.returncode or envelope.get('ok') is not True:
        error = _error_text(envelope)
        message = '发送失败：' + error
        if 'scope' in error.lower() or 'send_as_user' in error:
            message += '。' + SCOPE_HINT
        raise RuntimeError(message)
    with _lock:
        _cache.pop(agent_id, None)
    return {'sent': True, 'chat_id': info['chat_id']}
