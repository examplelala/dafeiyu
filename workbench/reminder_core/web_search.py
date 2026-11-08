"""A bounded search process; timeout kills the worker and its curl children."""
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit


def stop_tree(process):
    if process.poll() is not None:
        return
    if os.name == 'nt':
        try:
            subprocess.run(['taskkill.exe', '/PID', str(process.pid), '/T', '/F'],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           creationflags=subprocess.CREATE_NO_WINDOW, timeout=10)
        finally:
            if process.poll() is None:
                process.kill()
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def search_public(args, *, module_path=None, timeout=None, budget_seconds=None):
    path = Path(module_path or os.environ.get('FISH_WEBSEARCH') or
                Path.home()/'.claude/mcp/websearch_server.py')
    if not path.is_file():
        raise ValueError('本机搜索组件未安装，暂时无法搜索网页')
    timeout = float(timeout if timeout is not None else os.environ.get('FISH_SEARCH_TIMEOUT', '25'))
    if not math.isfinite(timeout) or not 0 < timeout <= 60:
        raise ValueError('搜索超时配置须在 0–60 秒之间')
    if budget_seconds is not None:
        if budget_seconds <= 0:
            raise ValueError('本轮时间已耗尽，此搜索未执行')
        timeout = min(timeout, budget_seconds)
    python = Path(sys.executable)
    if os.name == 'nt' and python.name.lower() == 'pythonw.exe':
        python = python.with_name('python.exe')
    options = {'creationflags': subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == 'nt' else {'start_new_session': True}
    body = dict(args, module_path=str(path), timeout=timeout)
    with tempfile.TemporaryDirectory(prefix='fish-search-') as temporary:
        # Windows pipe encoding otherwise defaults to the local code page,
        # corrupting Chinese queries before they reach the search adapter.
        env = os.environ | {key: temporary for key in ('TMP', 'TEMP', 'TMPDIR')}
        env.update(PYTHONIOENCODING='utf-8', PYTHONUTF8='1')
        process = subprocess.Popen([str(python), '-u', str(Path(__file__).with_name('search_worker.py'))],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, text=True, encoding='utf-8',
                                   env=env, **options)
        try:
            output, _ = process.communicate(json.dumps(body, ensure_ascii=False), timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                stop_tree(process)
            finally:
                process.communicate(timeout=5)
            raise ValueError('搜索超时，已停止本次搜索，请稍后再试') from None
        except BaseException:
            stop_tree(process)
            process.communicate(timeout=5)
            raise
    try:
        response = json.loads(output)
    except (ValueError, TypeError):
        raise ValueError('搜索组件返回格式错误') from None
    if not isinstance(response, dict):
        raise ValueError('搜索组件返回格式错误')
    if process.returncode or response.get('ok') is not True:
        raise ValueError(response.get('error') or '搜索服务未能返回有效结果')
    if 'low relevance' in str(response.get('engine', '')).lower() or '(stale)' in str(response.get('engine', '')).lower():
        raise ValueError('没有找到与问题相关的可靠搜索结果')
    results = []
    site = args.get('site')
    if not isinstance(response.get('results'), list):
        raise ValueError('搜索组件返回格式错误')
    for item in response['results']:
        if not isinstance(item, dict):
            continue
        url = str(item.get('url') or '')
        try:
            parsed = urlsplit(url)
        except ValueError:
            continue
        if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password:
            continue
        if site and not (parsed.hostname == site or parsed.hostname.endswith('.' + site)):
            continue
        results.append({key: str(item.get(key) or '') for key in ('title', 'url', 'snippet', 'date')})
    if not results:
        raise ValueError('没有找到符合条件的搜索结果')
    result = {'query': args['query'], 'engine': str(response.get('engine') or ''),
              'results': results[:args['count']]}
    if response.get('warnings'):
        result['warnings'] = response['warnings']
    return result
