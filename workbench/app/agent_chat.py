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
import re
import shlex
import subprocess
import threading
import time
from pathlib import Path

from core import wsl
from core.channels.feishu import envelope_from
from . import agent_cards
from chat_history.parsers import clean, text_content

AGENTS = {
    'bailong': {'name': '白龙', 'project': 'codex-deepseek', 'history': 'codex',
                'chat_id': 'oc_f55d6d76154d2087089e49a730408884'},
    'daxiaojie': {'name': '大小姐', 'project': 'daxiaojie', 'history': 'claude',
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
        return wsl.home('AGENT_WSL_HOME') / '.cc-connect' / 'sessions'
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


def _display_title(value):
    return ' '.join(clean(value or '').split())[:180]


def _session_name(sid, session, native_ids, names, custom_names):
    for identity in native_ids:
        if _display_title(custom_names.get(identity)):
            return _display_title(custom_names[identity]), 'custom'
    # A real native title is preferable to an old automatically copied prompt.
    for identity in native_ids:
        match = names.get(identity) or {}
        if match.get('source') == 'title' and _display_title(match.get('name')):
            return _display_title(match['name']), 'title'
    stored = _display_title(session.get('name'))
    if stored and stored != sid and not re.fullmatch(r'(?:会话\s*)?s\d+', stored, re.I):
        return stored, 'name'
    for identity in native_ids:
        match = names.get(identity) or {}
        if _display_title(match.get('name')):
            return _display_title(match['name']), 'first_message'
    for message in session.get('history') or []:
        if isinstance(message, dict) and message.get('role') == 'user':
            title = _display_title(text_content(message.get('content')))
            if title and not title.startswith('/'):
                return title, 'first_message'
    return ('新会话', 'empty') if not native_ids and not session.get('history') else ('未命名会话', 'untitled')


def sessions(agent_id, title_lookup=None):
    info = agent(agent_id)
    data = _read_store(info['project'], info['chat_id'])
    if data is None:
        return {'sessions': [], 'active': '', 'available': False}
    key = _user_key(data, info['chat_id'])
    ids = (data.get('user_sessions') or {}).get(key) or []
    active = (data.get('active_session') or {}).get(key) or ''
    rows = []
    native_by_session = {}
    for sid in ids:
        record = (data.get('sessions') or {}).get(sid) or {}
        if not isinstance(record, dict):
            native_by_session[sid] = []
            continue
        native_by_session[sid] = list(dict.fromkeys(str(value) for value in
            [record.get('agent_session_id'), *reversed(record.get('past_agent_session_ids') or [])] if value))
    native_ids = list(dict.fromkeys(value for values in native_by_session.values() for value in values))
    names = title_lookup(info['history'], native_ids) if title_lookup and native_ids else {}
    for sid in ids:
        sess = (data.get('sessions') or {}).get(sid)
        if not isinstance(sess, dict):
            continue
        agent_sid = str(sess.get('agent_session_id') or '')
        if not agent_sid and sess.get('past_agent_session_ids'):
            agent_sid = str(sess['past_agent_session_ids'][-1])
        name, name_source = _session_name(sid, sess, native_by_session[sid], names, data.get('session_names') or {})
        rows.append({'id': sid, 'name': name, 'name_source': name_source,
                     'agent_session_id': agent_sid,
                     'messages': len(sess.get('history') or []),
                     'updated': str(sess.get('updated_at') or '')[:16].replace('T', ' '),
                     'active': sid == active})
    rows.sort(key=lambda row: row['updated'], reverse=True)
    return {'sessions': rows, 'active': active, 'available': True}


def state(agent_id, title_lookup=None):
    info = agent(agent_id)
    result = {'id': agent_id, 'name': info['name'], 'chat_id': info['chat_id'],
              'open_url': 'https://applink.feishu.cn/client/chat/open?openChatId=' + info['chat_id']}
    result.update(sessions(agent_id, title_lookup=title_lookup))
    return result


def _cli(args, timeout=45, run=None):
    command = ['lark-cli', *args]
    if os.name == 'nt':
        command = wsl.shell('exec ' + shlex.join(command))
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
    result = {'sent': True, 'chat_id': info['chat_id']}
    data = envelope.get('data') or {}
    identity = data.get('message_id') if isinstance(data, dict) else None
    if identity:
        result['message'] = agent_cards.normalize_message({
            'message_id': identity, 'msg_type': 'text',
            'create_time': str(data.get('create_time') or int(time.time() * 1000)),
            'sender': {'sender_type': 'user'}, 'body': {'content': json.dumps({'text': text})}})
    return result


_CONTROL_SCRIPT = '''import http.client,json,pathlib,socket,sys
body=json.load(sys.stdin)
connection=http.client.HTTPConnection('localhost',timeout=70)
connection.sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
connection.sock.settimeout(70)
connection.sock.connect(str(pathlib.Path.home()/'.cc-connect/run/api.sock'))
connection.request('POST','/sessions/delete',json.dumps(body),{'Content-Type':'application/json'})
response=connection.getresponse()
print(json.dumps({'status':response.status,'data':json.load(response)}))
connection.close()
'''


def _control_request(payload, run=None):
    command = wsl.command(['python3', '-c', _CONTROL_SCRIPT])
    kwargs = {'input': json.dumps(payload), 'capture_output': True, 'text': True,
              'encoding': 'utf-8', 'errors': 'replace', 'timeout': 80}
    if os.name == 'nt':
        kwargs['creationflags'] = subprocess.CREATE_NO_WINDOW
    try:
        result = (run or subprocess.run)(command, **kwargs)
        response = json.loads(result.stdout) if not result.returncode else None
    except subprocess.TimeoutExpired:
        raise RuntimeError('删除结果暂未确认，请刷新会话列表核对，不要连续重试') from None
    except (ValueError, OSError):
        raise RuntimeError('无法连接助手的会话管理服务，请稍后重试') from None
    if not isinstance(response, dict) or not isinstance(response.get('data'), dict):
        raise RuntimeError('无法连接助手的会话管理服务，请稍后重试')
    return response


class SessionConflict(RuntimeError):
    pass


def delete_session(agent_id, session_id, expected_agent_id, run=None):
    info = agent(agent_id)
    if not isinstance(session_id, str) or not session_id or len(session_id) > 100 or not isinstance(expected_agent_id, str):
        raise ValueError('请提供有效的会话编号')
    data = _read_store(info['project'], info['chat_id'])
    key = _user_key(data or {}, info['chat_id'])
    if not data or session_id not in (data.get('user_sessions') or {}).get(key, []):
        raise ValueError('会话不存在或不属于当前聊天，请刷新后重试')
    target = (data.get('sessions') or {}).get(session_id) or {}
    native = str(target.get('agent_session_id') or '')
    if not native and target.get('past_agent_session_ids'):
        native = str(target['past_agent_session_ids'][-1])
    if native != expected_agent_id:
        raise SessionConflict('会话内容已变化，请刷新后再删除')
    response = _control_request({'project': info['project'], 'session_key': key,
        'session_id': session_id, 'agent_session_id': expected_agent_id}, run=run)
    status, result = response.get('status'), response['data']
    if status != 200 or result.get('deleted') is not True:
        errors = {'agent_busy': '助手正在处理消息，请结束后再删除会话',
                  'session_busy': '会话正在执行任务，暂时无法删除',
                  'session_changed': '会话内容已变化，请刷新后再删除',
                  'session_not_found': '会话不存在或不属于当前聊天，请刷新后重试',
                  'shared_session': '该会话的记录被其他会话共用，无法单独永久删除',
                  'delete_not_supported': '当前助手不支持删除会话记录',
                  'process_not_stopped': '会话进程尚未退出，未删除记录，请稍后重试',
                  'native_delete_failed': '会话文件删除未完成，请刷新核对后再重试',
                  'session_save_failed': '会话删除结果尚未成功保存，请刷新核对'}
        message = errors.get(result.get('error'), '会话删除未完成，请刷新核对后再重试')
        raise (SessionConflict if status == 409 else RuntimeError)(message)
    # Read the actual store back. Never report a UI-only removal as deletion.
    after = _read_store(info['project'], info['chat_id'])
    if not after or session_id in (after.get('sessions') or {}):
        raise RuntimeError('会话删除结果尚未同步，请刷新列表核对')
    return result
