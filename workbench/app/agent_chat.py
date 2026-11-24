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
import shutil
import uuid
import subprocess
import threading
import time
from pathlib import Path

from core import wsl
from core.channels.feishu import envelope_from
from . import agent_cards
from chat_history.parsers import clean, text_content

AGENTS = {
    'bailong': {'name': '白龙', 'hidden': True, 'project': 'codex-deepseek', 'history': 'codex',
                'chat_id': 'oc_f55d6d76154d2087089e49a730408884'},
    'daxiaojie': {'name': '大小姐', 'project': 'daxiaojie', 'history': 'claude',
                  'chat_id': 'oc_c536264a83a306779a5e5bef1fabe75f'},
}

INBOX_CONFIG = Path(__file__).resolve().parents[1] / 'input-secrets' / 'text-inbox' / 'chat.json'
INBOX_TEXT_BYTES = 120000


def _inbox():
    """A configured Feishu private chat, with no agent or model attached."""
    try:
        data = json.loads(INBOX_CONFIG.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    if (not isinstance(data, dict)
            or not re.fullmatch(r'oc_[A-Za-z0-9]+', str(data.get('chat_id', '')))):
        return None
    return {'name': '文本箱', 'chat_id': data['chat_id'], 'text_only': True}

SCOPE_HINT = ('以你的身份发消息需要一次性授权：在 WSL 里运行 '
              'lark-cli auth login --scope "im:message.send_as_user"，完成后即可发送。')

_CACHE_TTL = 3.0
_cache = {}
_lock = threading.Lock()


def agent(agent_id):
    info = None
    if isinstance(agent_id, str):
        info = _inbox() if agent_id == 'inbox' else AGENTS.get(agent_id)
    if not info:
        raise ValueError('未知的助手')
    return info


def list_agents(hide_bailong=False):
    rows = [{'id': key, 'name': info['name'], 'avatar_url': '/api/agents/'+key+'/avatar'}
            for key, info in AGENTS.items() if not (hide_bailong and info.get("hidden"))]
    if _inbox():
        rows.append({'id': 'inbox', 'name': '文本箱', 'text_only': True,
                     'avatar_url': '/inbox-avatar.png'})
    return rows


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
    if info.get('text_only'):
        return {'sessions': [], 'active': '', 'available': True, 'text_only': True}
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


# Images travel through lark-cli, which only accepts cwd-relative paths, so each
# upload/download works inside its own folder under the WSL user's home.
UPLOAD_ROOT = '.cache/dafeiyu-agent-uploads'
MAX_IMAGES = 4
MAX_IMAGE_BYTES = 10 * 1024 * 1024
_IMAGE_KEY = re.compile(r'img_[A-Za-z0-9_-]{4,120}')
_MESSAGE_ID = re.compile(r'om_[A-Za-z0-9_-]{4,120}')


def _uploads():
    return (wsl.home() if os.name == 'nt' else Path.home()) / UPLOAD_ROOT


def image_type(data):
    """(extension, mime) from the file signature, or None when it is not an image."""
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'png', 'image/png'
    if data.startswith(b'\xff\xd8\xff'):
        return 'jpg', 'image/jpeg'
    if data[:6] in (b'GIF87a', b'GIF89a'):
        return 'gif', 'image/gif'
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return 'webp', 'image/webp'
    if data[:2] == b'BM':
        return 'bmp', 'image/bmp'
    return None


def _cli(args, timeout=45, run=None, folder=None, input_text=None):
    command = ['lark-cli', *args]
    if os.name == 'nt':
        prefix = 'cd "$HOME"/' + shlex.quote(UPLOAD_ROOT + '/' + folder) + ' && ' if folder else ''
        command = wsl.shell(prefix + 'exec ' + shlex.join(command))
    kwargs = {'capture_output': True, 'text': True, 'encoding': 'utf-8',
              'errors': 'replace', 'timeout': timeout,
              'env': os.environ | {'LARKSUITE_CLI_NO_UPDATE_NOTIFIER': '1',
                                   'LARKSUITE_CLI_NO_SKILLS_NOTIFIER': '1'}}
    if input_text is not None:
        kwargs['input'] = input_text
    if os.name == 'nt':
        kwargs['creationflags'] = subprocess.CREATE_NO_WINDOW
    elif folder:
        kwargs['cwd'] = str(_uploads() / folder)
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
    result = _cli(['api', 'GET', '/open-apis/im/v1/messages', '--params', params, '--json',
                   *(['--as', 'user'] if info.get('text_only') else [])], run=run)
    envelope = _envelope(result)
    if result.returncode or envelope.get('ok') is not True:
        raise RuntimeError('飞书消息读取失败：' + _error_text(envelope))
    items = ((envelope.get('data') or {}).get('items')) or []
    items = sorted((item for item in items if isinstance(item, dict)),
                   key=lambda item: str(item.get('create_time') or '0'))
    if info.get('text_only'):
        items = [item for item in items if not item.get('deleted')]
    rows = [row for row in (agent_cards.normalize_message(item) for item in items) if row]
    if info.get('text_only'):
        for row in rows:
            if row['type'] == 'card' and row.get('card'):
                row['text'] = '\n'.join(value for value in
                    (row['card'].get('title'), row['card'].get('markdown')) if value)
                row['type'] = 'text'
                row.pop('card')
            row.pop('images', None)
        rows = [row for row in rows if row['type'] == 'text' and row.get('text', '').strip()]
    payload = {'messages': rows, 'chat_id': info['chat_id'], 'fetched_at': dt.datetime.now().isoformat(timespec='seconds')}
    with _lock:
        _cache[agent_id] = (time.monotonic(), payload)
    return payload


def _failure(envelope, prefix='发送失败：'):
    error = _error_text(envelope)
    message = prefix + error
    if 'scope' in error.lower() or 'send_as_user' in error:
        message += '。' + SCOPE_HINT
    return RuntimeError(message)


def _upload_images(images, run=None):
    """Upload validated image bytes as the user; returns Feishu image keys in order."""
    folder = uuid.uuid4().hex
    path = _uploads() / folder
    path.mkdir(parents=True, exist_ok=True)
    try:
        keys = []
        for index, data in enumerate(images, 1):
            name = 'image%d.%s' % (index, image_type(data)[0])
            (path / name).write_bytes(data)
            result = _cli(['im', 'images', 'create', '--as', 'user', '--data', '{"image_type":"message"}',
                           '--file', './' + name, '--format', 'json'], timeout=90, run=run, folder=folder)
            envelope = _envelope(result)
            data_field = envelope.get('data')
            key = data_field.get('image_key') if isinstance(data_field, dict) else None
            if result.returncode or envelope.get('ok') is not True or not key:
                raise _failure(envelope, '图片上传失败：')
            keys.append(str(key))
        return keys
    finally:
        shutil.rmtree(path, ignore_errors=True)


def _post_content(text, keys):
    lines = [[{'tag': 'text', 'text': line}] for line in text.split('\n')] if text else []
    lines += [[{'tag': 'img', 'image_key': key}] for key in keys]
    return json.dumps({'zh_cn': {'title': '', 'content': lines}}, ensure_ascii=False)


def check_images(images):
    if images is None:
        return []
    if not isinstance(images, list) or len(images) > MAX_IMAGES:
        raise ValueError('一次最多发送 %d 张图片' % MAX_IMAGES)
    for data in images:
        if not isinstance(data, bytes) or not data or image_type(data) is None:
            raise ValueError('仅支持 PNG、JPEG、GIF、WebP 或 BMP 图片')
        if len(data) > MAX_IMAGE_BYTES:
            raise ValueError('单张图片不能超过 10 MB')
    return images


def send(agent_id, text, run=None, images=None):
    info = agent(agent_id)
    text_only = info.get('text_only')
    if text_only and images:
        raise ValueError('文本箱只发送文字')
    images = check_images(images)
    if not isinstance(text, str) or (not text.strip() and not images):
        raise ValueError('消息内容为空')
    if not text_only:
        text = text.strip()
    if text_only and len(text.encode('utf-8')) > INBOX_TEXT_BYTES:
        raise ValueError('文字超过 120 KB，请拆分后发送')
    if not text_only and len(text) > 1800:
        raise ValueError('消息过长，请拆分后发送')
    if images:
        content = _post_content(text, _upload_images(images, run=run))
        args = ['--msg-type', 'post', '--content', content]
        sent = {'msg_type': 'post', 'body': {'content': content}}
    else:
        args = ['--text', text]
        sent = {'msg_type': 'text', 'body': {'content': json.dumps({'text': text})}}
    if text_only:
        # stdin avoids Windows' command-line length limit and preserves all whitespace.
        payload = {'receive_id': info['chat_id'], 'msg_type': 'text',
                   'content': sent['body']['content'], 'uuid': uuid.uuid4().hex}
        result = _cli(['api', 'POST', '/open-apis/im/v1/messages', '--as', 'user',
                       '--params', '{"receive_id_type":"chat_id"}', '--data', '-', '--json'],
                      run=run, input_text=json.dumps(payload, ensure_ascii=False))
    else:
        result = _cli(['im', '+messages-send', '--as', 'user', '--chat-id', info['chat_id'],
                       *args, '--json'], run=run)
    envelope = _envelope(result)
    if result.returncode or envelope.get('ok') is not True:
        raise _failure(envelope)
    with _lock:
        _cache.pop(agent_id, None)
    result = {'sent': True, 'chat_id': info['chat_id']}
    data = envelope.get('data') or {}
    identity = data.get('message_id') if isinstance(data, dict) else None
    if identity:
        result['message'] = agent_cards.normalize_message({
            'message_id': identity, 'create_time': str(data.get('create_time') or int(time.time() * 1000)),
            'sender': {'sender_type': 'user'}, **sent})
    return result


def image(agent_id, message_id, key, run=None):
    """Bytes and mime of an image in this agent's chat, cached by its immutable key."""
    if agent(agent_id).get('text_only'):
        raise ValueError('文本箱只接收文字')
    if not _MESSAGE_ID.fullmatch(message_id or '') or not _IMAGE_KEY.fullmatch(key or ''):
        raise ValueError('图片标识无效')
    cache = _uploads() / 'cache'
    cached = cache / key
    if cached.is_file():
        data = cached.read_bytes()
        kind = image_type(data)
        if kind:
            return data, kind[1]
    folder = uuid.uuid4().hex
    path = _uploads() / folder
    path.mkdir(parents=True, exist_ok=True)
    try:
        result = _cli(['im', '+messages-resources-download', '--as', 'user', '--message-id', message_id,
                       '--file-key', key, '--type', 'image', '--output', './image', '--json'],
                      timeout=60, run=run, folder=folder)
        envelope = _envelope(result)
        files = [item for item in path.iterdir() if item.is_file()]
        if result.returncode or envelope.get('ok') is not True or len(files) != 1:
            raise RuntimeError('图片读取失败：' + _error_text(envelope))
        data = files[0].read_bytes()
        kind = image_type(data)
        if not kind:
            raise RuntimeError('飞书返回的不是可显示的图片')
        cache.mkdir(parents=True, exist_ok=True)
        files[0].replace(cached)
        return data, kind[1]
    finally:
        shutil.rmtree(path, ignore_errors=True)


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
    if info.get('text_only'):
        raise ValueError('文本箱没有 AI 会话')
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
