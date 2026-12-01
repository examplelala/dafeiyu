"""Read each cc-connect bot's Feishu avatar; credentials stay in its WSL home."""
import base64
import json
import os
from pathlib import Path, PureWindowsPath
import subprocess
import tempfile
import threading
import time
import urllib.parse
import urllib.request

PROJECTS = {'codex-deepseek', 'daxiaojie', 'hakimi'}
MAX_IMAGE = 2 * 1024 * 1024
TTL = 3600
CACHE_DIR = Path(__file__).resolve().parents[1] / 'input-cache' / 'agent-avatars'
CUSTOM_DIR = CACHE_DIR / 'custom'
_cache = {}
_retry_at = {}
_lock = threading.Lock()


def image_type(body):
    if body.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'image/png'
    if body.startswith(b'\xff\xd8\xff'):
        return 'image/jpeg'
    if body.startswith((b'GIF87a', b'GIF89a')):
        return 'image/gif'
    if body[:4] == b'RIFF' and body[8:12] == b'WEBP':
        return 'image/webp'
    raise ValueError('Unsupported avatar image')


def _avatar_url(value):
    url = urllib.parse.urlsplit(value)
    if url.scheme != 'https' or not (url.hostname or '').endswith('.feishucdn.com'):
        raise ValueError('Unexpected Feishu avatar host')
    return value


class _AvatarRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _avatar_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _fetch(project, home=None):
    # Only executed in WSL/Linux, where Python includes tomllib.
    import tomllib
    config = tomllib.loads(((home or Path.home())/'.cc-connect/config.toml').read_text('utf-8'))
    selected = next(p for p in config.get('projects', []) if p.get('name') == project)
    options = next(p['options'] for p in selected.get('platforms', []) if p.get('type') == 'feishu')
    request = urllib.request.Request('https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal',
        data=json.dumps({key:options[key] for key in ('app_id','app_secret')}).encode(),
        headers={'Content-Type':'application/json'})
    with urllib.request.urlopen(request, timeout=10) as response:
        token = json.load(response)['tenant_access_token']
    request = urllib.request.Request('https://open.feishu.cn/open-apis/bot/v3/info/',
        headers={'Authorization':'Bearer '+token})
    with urllib.request.urlopen(request, timeout=10) as response:
        url = _avatar_url(json.load(response)['bot']['avatar_url'])
    opener = urllib.request.build_opener(_AvatarRedirect())
    with opener.open(url, timeout=10) as response:
        body = response.read(MAX_IMAGE + 1)
    if len(body) > MAX_IMAGE:
        raise ValueError('Avatar image too large')
    return body, image_type(body)


def _load(project):
    if os.name != 'nt':
        return _fetch(project)
    path = PureWindowsPath(__file__)
    script = '/mnt/'+path.drive[0].lower()+'/'+('/'.join(path.parts[1:]))
    from core import wsl  # Lazy: this file also runs as a bare script inside WSL.
    result = subprocess.run(wsl.command(['python3',script,project]),
        capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=35,
        creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise RuntimeError('Feishu avatar unavailable')
    value = json.loads(result.stdout)
    body = base64.b64decode(value['image'], validate=True)
    if len(body) > MAX_IMAGE:
        raise ValueError('Avatar image too large')
    return body, image_type(body)


def _saved(project):
    try:
        with (CACHE_DIR / project).open('rb') as stream:
            body = stream.read(MAX_IMAGE + 1)
        if len(body) > MAX_IMAGE:
            return None
        return (time.monotonic() - TTL, body, image_type(body))
    except (OSError, ValueError):
        return None


def _save(project, body):
    temporary = None
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=CACHE_DIR, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(body)
        os.replace(temporary, CACHE_DIR / project)
    except OSError:
        pass  # A read-only cache must not make a valid avatar unavailable.
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def custom_avatar(project):
    if project not in PROJECTS:
        raise ValueError('Unknown avatar project')
    try:
        with (CUSTOM_DIR / project).open('rb') as stream:
            body = stream.read(MAX_IMAGE + 1)
        if not body or len(body) > MAX_IMAGE:
            return None
        return body, image_type(body)
    except (OSError, ValueError):
        return None


def avatar_version(project):
    if project not in PROJECTS:
        return ''
    try:
        return str((CUSTOM_DIR / project).stat().st_mtime_ns)
    except OSError:
        return ''


def avatar(project):
    if project not in PROJECTS:
        raise ValueError('Unknown avatar project')
    custom = custom_avatar(project)
    if custom:
        return custom
    # One fetch per project/hour, including simultaneous header/nav/message images.
    with _lock:
        now = time.monotonic()
        cached = _cache.get(project)
        if cached is None:
            cached = _saved(project)
            if cached:
                _cache[project] = cached
        if cached and now - cached[0] < TTL:
            return cached[1:]
        if now < _retry_at.get(project, 0):
            if cached:
                return cached[1:]
            raise RuntimeError('飞书头像暂不可用')
        try:
            body, content_type = _load(project)
        except Exception:
            _retry_at[project] = now + 60
            if cached:
                return cached[1:]
            raise RuntimeError('飞书头像暂不可用') from None
        _cache[project] = (time.monotonic(), body, content_type)
        _save(project, body)
        _retry_at.pop(project, None)
        return body, content_type


if __name__ == '__main__':
    import sys
    try:
        project = sys.argv[1]
        if project not in PROJECTS:
            raise ValueError('Unknown project')
        body, content_type = _fetch(project)
        print(json.dumps({'image':base64.b64encode(body).decode('ascii')}))
    except Exception:
        print(json.dumps({'error':'Feishu avatar unavailable'}))
        sys.exit(1)
