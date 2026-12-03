"""Food tool contracts, shared-location policy and bounded result projection.

No CLI, HTML renderer or browser ownership code belongs in this adapter.
"""
from __future__ import annotations

import copy
import json
import math
from pathlib import Path

from core.contracts import InvocationContext
from core.location import preferred_location as _preferred_location, read_location as _read_location, update_link as _update_link
from reminder_core import mcp_client as mcp

STRING = {'type': 'string'}


def result_ok(result):
    """One success rule for batch aggregation, detail selection and receipts."""
    return bool(isinstance(result, dict) and result.get('ok') and not result.get('error')
                and (result.get('data') or {}).get('status') != 'failed')


def _required(args, *names):
    missing = [name for name in names if not str(args.get(name) or '').strip()]
    if missing:
        raise ValueError('缺少参数：' + '、'.join(missing))


def _shared_fix(kind='auto'):
    """Return the best usable shared fix: phone first, then computer."""
    try:
        path = Path(__file__).resolve().parents[1] / 'reminder.sqlite3'
        location = _preferred_location(path) if kind == 'auto' else _read_location(path, kind=kind)
        if location and kind != 'auto':
            location = dict(location, kind=kind) if location.get('usable') else None
        fix = (location or {}).get('fix') or {}
        if location and fix.get('latitude') is not None and fix.get('longitude') is not None:
            return {'latitude': float(fix['latitude']), 'longitude': float(fix['longitude']),
                    'source': 'shared-' + location['kind'],
                    'accuracy_m': fix.get('accuracy_m'), 'observed_at': fix.get('observed_at')}
    except (OSError, ValueError, TypeError):
        pass
    return None


def _food_result(result):
    """Keep IDs and completeness structured instead of cutting a menu's JSON."""
    result = copy.deepcopy(result)
    data = result.get('data')
    if not isinstance(data, dict):
        return mcp.limit_result(result)
    if isinstance(data.get('diagnostics'), dict):
        for field in ('responses', 'failed_requests', 'api_errors'):
            if isinstance(data['diagnostics'].get(field), list):
                data['diagnostics'][field] = data['diagnostics'][field][-10:]
    categories = data.get('categories') or []
    total = sum(len(c.get('items', [])) for c in categories)
    while len(json.dumps(result, ensure_ascii=False)) > mcp.MAX_OUTPUT - 500:
        largest = max(categories, key=lambda c: len(c.get('items', [])), default={})
        if largest.get('items'):
            largest['items'].pop()
            data['truncated'] = True
            completeness = data.setdefault('completeness', {})
            completeness['available_items'] = total
            completeness['returned_items'] = sum(len(c.get('items', [])) for c in categories)
            completeness['status'] = 'partial'
        elif len(data.get('shops', [])) > 1:
            data.setdefault('available_shops', len(data['shops']))
            data['shops'].pop()
            data['truncated'] = True
        elif len(data.get('reviews', [])) > 1:
            data.setdefault('available_reviews', len(data['reviews']))
            data['reviews'].pop()
            data['truncated'] = True
            data.setdefault('completeness', {})['returned_reviews'] = len(data['reviews'])
        else:
            break
    return mcp.limit_result(result)


def _meituan_food(args, ctx, key):
    operation = args.get('operation') or 'nearby'
    names = {'nearby': 'mt_nearby_food', 'search': 'mt_search_food', 'menu': 'mt_shop_menu', 'reviews': 'mt_shop_reviews'}
    if operation not in names:
        raise ValueError('不支持的外卖操作')
    if operation == 'search':
        _required(args, 'keyword')
    if operation == 'reviews':
        _required(args, 'poi_id')
    if operation == 'menu' and not (args.get('poi_id') or args.get('shop_name')):
        raise ValueError('menu 需要搜索结果的 poi_id 或完整分店 shop_name；不能按关键词自动选择第一家')
    payload = {k: args[k] for k in ('lat', 'lng', 'limit', 'keyword', 'shop_name', 'poi_id') if args.get(k) is not None}
    if ('lat' in payload) != ('lng' in payload):
        raise ValueError('lat/lng 必须同时提供')
    source = args.get('location_source', 'auto')
    if source not in ('auto', 'phone', 'computer'):
        raise ValueError('location_source 只能是 auto、phone 或 computer')
    fix = None
    if 'lat' in payload:
        for name, bound in (('lat', 90), ('lng', 180)):
            value = payload[name]
            if type(value) not in (int, float) or not math.isfinite(value) or abs(value) > bound:
                raise ValueError('lat/lng 必须是有效数值坐标')
        source = 'argument'
    else:
        fix = _shared_fix(source)
        if fix is None:
            base = Path(__file__).resolve().parents[1]
            links = {kind: _update_link(base, kind) for kind in ('phone', 'computer')}
            return {'error': '没有可用的指定设备位置。请提供地点或刷新定位后再查。',
                    'error_code': 'needs_location', 'needs_location': True,
                    'location_update': {kind: {'url': value['url'], 'markdown': value['markdown']}
                                        for kind, value in links.items()}}
        payload['lat'], payload['lng'] = fix['latitude'], fix['longitude']
        source = fix['source']
    result = mcp.call_tool(mcp.MEITUAN, names[operation], payload, timeout=65, raw=True)
    if isinstance(result.get('data'), dict):
        result['data']['location_source'] = source
        if fix:
            result['data']['location_accuracy_m'] = fix.get('accuracy_m')
            result['data']['location_observed_at'] = fix.get('observed_at')
    return _food_result(result)


def _dianping_deals(args, ctx, key):
    operation = args.get('operation') or 'nearby'
    if operation == 'nearby':
        payload = {}
        for name in ('keyword', 'city_id', 'limit'):
            if args.get(name) is not None:
                payload[name] = args[name]
        if not args.get('city_id'):
            return {'error': '请先明确点评查询城市并传 city_id（成都为 8）；不能默认成都。', 'error_code': 'needs_city'}
        return _food_result(mcp.call_tool(mcp.MEITUAN, 'dp_nearby_deals', payload, timeout=65, raw=True))
    if operation == 'shop':
        _required(args, 'shop_url')
        return _food_result(mcp.call_tool(mcp.MEITUAN, 'dp_shop_deals',
                             {'shop_url': str(args['shop_url']).strip()}, timeout=65, raw=True))
    raise ValueError('不支持的点评操作')


def query_food(request):
    """Dispatch a validated local request; Windows/WSL transport is a CLI concern."""
    if (not isinstance(request, dict) or request.get('tool') not in ('nearby_food', 'dianping_deals')
            or not isinstance(request.get('arguments'), dict)):
        return {'error': '需要 tool=nearby_food/dianping_deals 和 arguments 对象', 'error_code': 'invalid_arguments'}
    handler = _meituan_food if request['tool'] == 'nearby_food' else _dianping_deals
    try:
        return handler(request['arguments'], InvocationContext('food-cli'), 'food-cli')
    except ValueError as exc:
        return {'error': str(exc), 'error_code': 'invalid_arguments'}


def tools():
    """Return workbench registry specs using the shared food handlers."""
    return [
        ('nearby_food',
         '查询美团外卖：nearby 查附近，search 按关键词搜索，menu 读取选定分店，reviews 读取该分店评价正文及评分（需 poi_id）。用户指定坐标优先，否则手机位置、电脑位置；都没有则 needs_location。菜单和评价沿用搜索的 poi_id 与同组坐标，遵守 completeness/truncated。查询会切换账号当前收货地址，但不下单。失败时按 error_code 说明，不连续重试。',
         {'operation': {'type': 'string', 'enum': ['nearby', 'search', 'menu', 'reviews']},
          'keyword': STRING, 'shop_name': STRING, 'poi_id': STRING,
          'lat': {'type': 'number'}, 'lng': {'type': 'number'},
          'location_source': {'type': 'string', 'enum': ['auto', 'phone', 'computer']},
          'limit': {'type': 'integer', 'minimum': 1, 'maximum': 40}},
         ['operation'], _meituan_food),
        ('dianping_deals',
         '查询大众点评团购：nearby 按明确 city_id 和关键词搜索商户，不是坐标附近查询；必须明确城市，不默认成都（成都 ID 为 8）。shop 沿用搜索返回的 shop_url 读取套餐、代金券和页面价格。未加载团购区不等于没有团购；遵守 completeness 和 error_code。需要 PC 登录态，不购买、不核销。',
         {'operation': {'type': 'string', 'enum': ['nearby', 'shop']},
          'keyword': STRING, 'city_id': {'type': 'integer'},
          'shop_url': STRING,
          'limit': {'type': 'integer', 'minimum': 1, 'maximum': 40}},
         ['operation'], _dianping_deals),
    ]
