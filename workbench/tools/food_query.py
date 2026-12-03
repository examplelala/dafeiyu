"""One-shot food query entry for Windows and WSL; no additional service.

Read {"tool":"nearby_food"|"dianping_deals", "arguments":{...}} from stdin.
WSL delegates to Windows Python so localhost and Chrome refer to the right OS.
"""
import json
import os
from pathlib import Path
import re
import subprocess
import sys

BASE = Path(__file__).resolve().parents[1]


def windows_bridge_command(script, python_exe=None):
    script_match = re.fullmatch(r'/mnt/([a-z])/(.+)', str(script))
    if not script_match:
        raise ValueError('查询脚本必须位于 Windows 可访问的挂载盘')
    python_exe = python_exe or os.environ.get('FISH_WINDOWS_PYTHON', 'E:/Python3.10/python.exe')
    python_match = re.fullmatch(r'([A-Za-z]):[\\/](.+)', python_exe)
    if not python_match:
        raise ValueError('FISH_WINDOWS_PYTHON 必须是 Windows Python 的绝对路径')
    executable = '/mnt/' + python_match[1].lower() + '/' + python_match[2].replace('\\', '/')
    target = script_match[1].upper() + ':/' + script_match[2]
    return [executable, target]


def query(request):
    if not isinstance(request, dict) or request.get('tool') not in ('nearby_food', 'dianping_deals') or not isinstance(request.get('arguments'), dict):
        return {'error': '需要 tool=nearby_food/dianping_deals 和 arguments 对象', 'error_code': 'invalid_arguments'}
    if os.name != 'nt':
        try:
            result = subprocess.run(windows_bridge_command(Path(__file__).resolve()),
                input=json.dumps(request, ensure_ascii=False).encode('utf-8'),
                capture_output=True, timeout=75)
            return json.loads(result.stdout.decode('utf-8-sig'))
        except (OSError, ValueError, subprocess.TimeoutExpired):
            return {'error': 'WSL 无法调用 Windows 查询入口；请检查 Windows Python 与互操作权限。',
                    'error_code': 'windows_bridge_unavailable'}
    sys.path[:0] = [str(BASE), str(BASE.parent)]
    from app.food_tools import query_food
    return query_food(request)


def main():
    sys.stdin.reconfigure(encoding='utf-8')
    sys.stdout.reconfigure(encoding='utf-8')
    try:
        request = json.load(sys.stdin)
    except ValueError:
        result = {'error': '输入不是有效 JSON', 'error_code': 'invalid_arguments'}
    else:
        result = query(request)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result.get('ok') else 1


if __name__ == '__main__':
    raise SystemExit(main())
