"""One-shot food + deal search, fixed renderer and owned-browser cleanup.

JSON stdin: city_name/city_id, food_keyword, deal_keyword, optional limits.
WSL delegates once to Windows; independent platforms run concurrently there.
"""
import datetime as dt
import json
import os
from pathlib import Path
import subprocess
import sys

BASE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(BASE), str(BASE.parent)]
from tools.food_query import windows_bridge_command
from app.food_service import explore, validate_request, query_summary


def main():
    sys.stdin.reconfigure(encoding='utf-8'); sys.stdout.reconfigure(encoding='utf-8')
    try:
        request = json.load(sys.stdin)
        validate_request(request)
        if os.name != 'nt':
            proc = subprocess.run(windows_bridge_command(Path(__file__).resolve()),
                input=json.dumps(request, ensure_ascii=False).encode('utf-8'), capture_output=True, timeout=150)
            print(proc.stdout.decode('utf-8-sig'), end='')
            return proc.returncode
        result = explore(request)
        directory = BASE.parent / 'tools/meituan-mcp/.local/queries'
        directory.mkdir(parents=True, exist_ok=True)
        stamp = dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
        (directory / (stamp + '.json')).write_text(json.dumps(result, ensure_ascii=False), encoding='utf-8')
        summary = query_summary(result)
        print(json.dumps(summary, ensure_ascii=False))
        return 0 if result['ok'] else 1
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        # Do not print bridge stderr or endpoint URLs containing credentials.
        print(json.dumps({'error': str(exc) if isinstance(exc, ValueError) else '查询入口未完成，请核对执行记录',
                          'error_code': 'query_failed'}, ensure_ascii=False))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
