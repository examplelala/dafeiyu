"""Run one local search adapter in an expendable process, without app state."""
import contextlib
import importlib.util
import inspect
import json
from pathlib import Path
import sys
import time


def search_once(body):
    path = Path(body['module_path'])
    spec = importlib.util.spec_from_file_location('_fish_search_adapter', path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    with contextlib.redirect_stdout(sys.stderr):
        spec.loader.exec_module(module)
    # Leave time for engine fallbacks inside the parent's hard deadline.
    deadline = time.monotonic() + float(body['timeout'])
    transport = getattr(module, 'http_get_ex', None)
    if transport:
        def bounded_transport(url, **kwargs):
            remaining = deadline - time.monotonic()
            if remaining < 1:
                raise TimeoutError('搜索时间已耗尽')
            kwargs['timeout'] = min(float(kwargs.get('timeout') or 10), 6, remaining)
            return transport(url, **kwargs)
        module.http_get_ex = bounded_transport
    search = module.web_search
    supported = inspect.signature(search).parameters
    variadic = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in supported.values())
    kwargs = {'count': body['count']}
    query = body['query']
    warnings = []
    for key in ('freshness', 'site'):
        if key in supported or variadic:
            kwargs[key] = body.get(key)
        elif key == 'site' and body.get(key):
            query += ' site:' + body[key]
        elif key == 'freshness' and body.get(key):
            warnings.append('搜索组件不支持按时间筛选，本次结果未按时间过滤。')
    # Never reuse a stale or irrelevant adapter cache as new evidence.
    if 'fresh' in supported:
        kwargs['fresh'] = True
    with contextlib.redirect_stdout(sys.stderr):
        response = search(query, **kwargs)
    results, engine = response[:2]
    metadata = response[2] if len(response) > 2 and isinstance(response[2], dict) else {}
    if body.get('freshness') and metadata.get('freshness_enforced') is False:
        warnings.append('搜索来源未能保证请求的时间范围。')
    return {'results': results, 'engine': engine, 'warnings': warnings}


def main():
    try:
        body = json.loads(sys.stdin.read())
        result = search_once(body)
        print(json.dumps({'ok': True, **result}, ensure_ascii=False), flush=True)
    except Exception:
        # Adapter diagnostics can contain proxy configuration; keep them local.
        print(json.dumps({'ok': False, 'error': '搜索服务未能返回有效结果，请稍后再试'}, ensure_ascii=False), flush=True)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
