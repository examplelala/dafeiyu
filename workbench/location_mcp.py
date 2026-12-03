#!/usr/bin/env python3
"""Shared, local, read-only MCP for the latest explicitly shared phone location."""
import json
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.location import read_location, preferred_location, update_link

TOOL = {'name': 'get-current-location',
        'description': '读取共享位置：优先手机位置，手机不可用时用电脑位置（preferred 已按此顺序选好）。用户明确给出的地点或坐标优先于 preferred。仅 usable=true 时使用 fix；手机和电脑都不可用时不要猜坐标，把 update.markdown 和 instruction 给用户，请用户给地点或刷新定位。此工具只读，不代表刚完成定位；更新后重新读取。',
        'inputSchema': {'type': 'object', 'properties': {}, 'additionalProperties': False}}


def respond(request, database=None):
    identity = request.get('id')
    if identity is None:
        return None
    method = request.get('method')
    if method == 'initialize':
        result = {'protocolVersion': '2025-06-18', 'capabilities': {'tools': {}},
                  'serverInfo': {'name': 'dafeiyu-user-location', 'version': '1.0.0'}}
    elif method == 'ping':
        result = {}
    elif method == 'tools/list':
        result = {'tools': [TOOL]}
    elif method == 'tools/call' and request.get('params', {}).get('name') == TOOL['name']:
        if request['params'].get('arguments'):
            return {'jsonrpc': '2.0', 'id': identity, 'error': {'code': -32602, 'message': '此查询无需参数'}}
        path = database or Path(__file__).resolve().parent / 'reminder.sqlite3'
        location = read_location(path)
        value = {k: location[k] for k in ('usable', 'reason', 'max_age_hours')}
        value['fix'] = location['fix'] if location['usable'] else {}
        value['update'] = update_link(Path(path).parent)
        computer = read_location(path, kind='computer')
        value['computer'] = {k: computer[k] for k in ('usable', 'reason', 'max_age_hours')}
        value['computer']['fix'] = computer['fix'] if computer['usable'] else {}
        value['computer']['update'] = update_link(Path(path).parent, 'computer')
        preferred = preferred_location(path)
        value['preferred'] = ({'kind': preferred['kind'], 'fix': preferred['fix']}
                              if preferred else None)
        result = {'content': [{'type': 'text', 'text': json.dumps(value, ensure_ascii=False)}]}
    else:
        return {'jsonrpc': '2.0', 'id': identity, 'error': {'code': -32601, 'message': '未知的只读位置查询'}}
    return {'jsonrpc': '2.0', 'id': identity, 'result': result}


def main():
    for line in sys.stdin:
        try:
            request = json.loads(line)
            if not isinstance(request, dict):
                raise ValueError()
            result = respond(request)
        except (ValueError, TypeError):
            result = {'jsonrpc': '2.0', 'id': None, 'error': {'code': -32700, 'message': '无效 JSON 请求'}}
        if result is not None:
            print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
