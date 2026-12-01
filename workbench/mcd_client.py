"""Authenticated read-only client for McDonald's official MCP, standard library only."""
from __future__ import annotations
import json
from pathlib import Path
import urllib.request

ENDPOINT = 'https://mcp.mcd.cn'
TOKEN_PATH = Path(__file__).resolve().parent / 'input-secrets' / 'mcd-token.txt'
READ_TOOLS = frozenset({
    'query-nearby-stores', 'query-meals', 'query-meal-detail', 'calculate-price',
    'query-my-coupons', 'query-store-coupons', 'campaign-calendar',
    'list-nutrition-foods',
})


class Client:
    def __init__(self, token_path=TOKEN_PATH, timeout=25):
        self.token = Path(token_path).read_text(encoding='utf-8-sig').strip()
        if not self.token:
            raise ValueError('麦当劳 Token 为空')
        self.timeout = timeout
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def request(self, method, params=None):
        if method not in ('tools/list', 'tools/call'):
            raise ValueError('不支持的 MCP 方法')
        if method == 'tools/call' and (params or {}).get('name') not in READ_TOOLS:
            raise ValueError('仅允许麦当劳只读查询工具')
        body = {'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params or {}}
        request = urllib.request.Request(ENDPOINT, json.dumps(body).encode('utf-8'), headers={
            'Authorization': 'Bearer ' + self.token, 'Content-Type': 'application/json',
            'Accept': 'application/json, text/event-stream', 'MCP-Protocol-Version': '2025-06-18',
        })
        try:
            with self.opener.open(request, timeout=self.timeout) as response:
                raw = response.read(8 * 1024 * 1024).decode('utf-8-sig')
            if raw.lstrip().startswith('data:') or raw.lstrip().startswith('event:'):
                payloads = [json.loads(line[5:].strip()) for line in raw.splitlines()
                            if line.startswith('data:') and line[5:].strip()]
                payload = next(p for p in payloads if 'result' in p or 'error' in p)
            else:
                payload = json.loads(raw)
            if 'error' in payload:
                raise ValueError('远端返回 MCP 错误')
            return payload['result']
        except Exception as exc:
            # Never include a request, Authorization header or response body in logs.
            raise RuntimeError('麦当劳 MCP 请求失败（%s）' % type(exc).__name__) from None

    def call(self, name, arguments):
        result = self.request('tools/call', {'name': name, 'arguments': arguments})
        if result.get('isError'):
            raise RuntimeError('麦当劳工具未成功：' + name)
        data = result.get('structuredContent')
        if data is None:
            text = '\n'.join(c.get('text', '') for c in result.get('content', []) if c.get('type') == 'text')
            raw = text.split('## Original Response', 1)[-1].strip()
            if raw.startswith('```'):
                raw = raw.split('\n', 1)[1]
            try:
                data, _ = json.JSONDecoder().raw_decode(raw)
            except ValueError:
                raise RuntimeError('麦当劳工具响应无法解析：' + name) from None
        if (not isinstance(data, dict) or 'data' not in data or data.get('success') is False
                or data.get('code') not in (None, 0, 200, '0', '200')):
            raise RuntimeError('麦当劳工具返回业务错误：' + name)
        if data['data'] is None:
            raise RuntimeError('麦当劳工具返回空数据：' + name)
        return data['data']
