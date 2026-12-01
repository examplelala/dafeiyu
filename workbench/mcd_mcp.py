#!/usr/bin/env python3
"""Stdio MCP adapter; exposes an explicit read-only subset, keeps the token on disk."""
import json
import sys
from mcd_client import Client, READ_TOOLS


def respond(request, client_factory=Client):
    method = request.get('method')
    identity = request.get('id')
    if identity is None:
        return None
    try:
        if method == 'initialize':
            result = {'protocolVersion': '2025-06-18', 'capabilities': {'tools': {}},
                      'serverInfo': {'name': 'dafeiyu-mcd-readonly', 'version': '1.0.0'}}
        elif method == 'ping':
            result = {}
        elif method == 'tools/list':
            remote = client_factory().request('tools/list')
            result = {'tools': [{k: v for k, v in tool.items() if k != 'outputSchema'}
                                for tool in remote['tools'] if tool['name'] in READ_TOOLS]}
            for tool in result['tools']:
                if tool['name'] == 'query-nearby-stores':
                    tool['description'] = '用户问“我附近”时先读取共享 user-location MCP 的 get-current-location 取得有效手机坐标。' + tool['description']
        elif method == 'tools/call':
            params = request.get('params') or {}
            if params.get('name') not in READ_TOOLS:
                raise ValueError('仅允许麦当劳只读查询工具')
            result = client_factory().request(method, params)
        else:
            return {'jsonrpc': '2.0', 'id': identity, 'error': {'code': -32601, 'message': '未知方法'}}
        return {'jsonrpc': '2.0', 'id': identity, 'result': result}
    except Exception as exc:
        return {'jsonrpc': '2.0', 'id': identity, 'error': {'code': -32603, 'message': str(exc)}}


def main():
    for line in sys.stdin:
        try:
            result = respond(json.loads(line))
        except (ValueError, TypeError):
            result = {'jsonrpc': '2.0', 'id': None, 'error': {'code': -32700, 'message': '无效 JSON 请求'}}
        if result is not None:
            print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
