"""Call the running Windows workbench from a Claude Code skill, without a second server."""
import argparse
import hashlib
import hmac
import http.cookiejar
import json
import os
from pathlib import Path
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request


def main():
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('list', 'call'))
    parser.add_argument('--input', default='-')
    args = parser.parse_args()
    payload = None
    if args.command == 'call':
        payload = sys.stdin.read() if args.input == '-' else Path(args.input).read_text(encoding='utf-8-sig')
        json.loads(payload)
    if os.name != 'nt':
        script = Path(__file__).resolve()
        value = str(script)
        if not value.startswith('/mnt/') or value[6:7] != '/':
            raise ValueError('请从 Windows 工作台项目调用此工具')
        script_win = value[5].upper() + ':/' + value[7:]
        result = subprocess.run([os.environ.get('REMINDER_WINDOWS_PYTHON', '/mnt/e/Python3.10/python.exe'),
            script_win, args.command], input=payload, capture_output=True, text=True, encoding='utf-8',
            errors='replace', timeout=150, env=os.environ | {'PYTHONIOENCODING':'utf-8'})
        sys.stdout.write(result.stdout)
        sys.stderr.write(result.stderr)
        return result.returncode
    password = (Path(__file__).resolve().parent/'remote-access.key').read_text(encoding='utf-8-sig').strip()
    origin = 'http://127.0.0.1:8765'
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    opener.open(urllib.request.Request(origin+'/login', urllib.parse.urlencode({'password':password}).encode(),
        headers={'Origin':origin}), timeout=20).close()
    token = hmac.new(password.encode(), b'reminder-page-v1', hashlib.sha256).hexdigest()
    path = '/api/assistant/tools' if args.command == 'list' else '/api/assistant/tools/invoke'
    request = urllib.request.Request(origin+path, data=payload.encode() if payload is not None else None,
        headers={'Origin':origin,'Content-Type':'application/json','X-Reminder-Token':token})
    try:
        with opener.open(request, timeout=120) as response:
            print(response.read().decode('utf-8'))
        return 0
    except urllib.error.HTTPError as exc:
        print(exc.read().decode('utf-8', errors='replace'))
        return 1


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({'error':str(exc)}, ensure_ascii=False))
        raise SystemExit(1)
