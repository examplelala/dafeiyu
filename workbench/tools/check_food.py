"""Explicit, sequential live smoke checks through the real workbench wrappers.

Run on Windows. With no --live this only reads MCP health, never opens Chrome.
Results remain in the ignored tools/meituan-mcp/.local directory.
"""
import argparse
import datetime as dt
import json
import sys
import urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(BASE), str(BASE.parent)]
from app import food_tools as food
from core.contracts import InvocationContext


def summary(operation, result):
    data = result.get('data') or {}
    return {'operation': operation, 'ok': bool(result.get('ok')),
            'status': data.get('status'), 'error': result.get('error'),
            'error_code': result.get('error_code'),
            'location_source': data.get('location_source'),
            'drift_m': (data.get('location') or {}).get('drift_m'),
            'counts': {k: len(data[k]) for k in ('shops', 'categories', 'meals', 'coupons') if isinstance(data.get(k), list)},
            'items': (data.get('completeness') or {}).get('returned_items'),
            'with_poi_id': sum(bool(s.get('poi_id')) for s in data.get('shops', [])),
            'diagnostics': data.get('diagnostics') or result.get('details', {}).get('diagnostics')}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live', action='store_true')
    parser.add_argument('--scenario', choices=['search', 'nearby', 'dianping', 'all'], default='search')
    parser.add_argument('--query', default='火锅')
    parser.add_argument('--city-id', type=int)
    args = parser.parse_args()
    if not args.live:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(food.mcp.MEITUAN.rsplit('/mcp', 1)[0] + '/health', timeout=3) as response:
            print(json.dumps(json.load(response), ensure_ascii=False, indent=2))
        return 0
    if args.scenario in ('all', 'dianping') and not args.city_id:
        parser.error('点评实测必须明确传 --city-id；不猜城市')
    ctx = InvocationContext('food-smoke', user_text='验证正常搜索和读取数据')
    results = []
    def save(operation, result):
        results.append({'operation': operation, 'result': result})
        print(json.dumps(summary(operation, result), ensure_ascii=False), flush=True)
        return result.get('data') or {}
    if args.scenario in ('all', 'search'):
        data = save('search', food._meituan_food({'operation':'search', 'keyword':args.query, 'limit':3}, ctx, 'smoke-search'))
        shops = [s for s in data.get('shops', []) if s.get('poi_id')]
        if shops:
            location = data.get('location', {}).get('requested', {})
            save('menu', food._meituan_food({'operation':'menu', 'poi_id':shops[0]['poi_id'], **location}, ctx, 'smoke-menu'))
    if args.scenario in ('all', 'dianping'):
        data = save('dianping_search', food._dianping_deals({'operation':'nearby', 'keyword':args.query, 'city_id':args.city_id, 'limit':3}, ctx, 'smoke-dp'))
        shops = [s for s in data.get('shops', []) if s.get('url')]
        if shops:
            save('dianping_deals', food._dianping_deals({'operation':'shop', 'shop_url':shops[0]['url']}, ctx, 'smoke-deals'))
    if args.scenario in ('all', 'nearby'):
        save('nearby', food._meituan_food({'operation':'nearby', 'limit':3}, ctx, 'smoke-nearby'))
    directory = BASE.parent / 'tools' / 'meituan-mcp' / '.local'
    directory.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    destination = directory / ('smoke-' + stamp + '.json')
    destination.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding='utf-8')
    print('Saved smoke evidence:', destination)
    return 0 if results and all(r['result'].get('ok') for r in results) else 1


if __name__ == '__main__':
    raise SystemExit(main())
