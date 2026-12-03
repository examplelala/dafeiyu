"""Coordinate independent food platforms, cleanup and optional result publication."""
import concurrent.futures
import json
from pathlib import Path
import time
import urllib.error
import urllib.request

from .food_tools import query_food, result_ok

BASE = Path(__file__).resolve().parents[1]


def validate_request(request):
    if not isinstance(request, dict):
        raise ValueError('查询请求必须为对象')
    clean = {}
    for name in ('food_keyword', 'deal_keyword'):
        value = request.get(name, '')
        if not isinstance(value, str) or len(value) > 120:
            raise ValueError(name + ' 必须是最多 120 字的字符串')
        clean[name] = value.strip()
    if not any(clean.values()):
        raise ValueError('至少指定外卖或团购关键词')
    city = request.get('city_name', '')
    if not isinstance(city, str) or len(city) > 40:
        raise ValueError('城市名称无效')
    clean['city_name'] = city.strip()
    city_id = request.get('city_id')
    known = json.loads((BASE.parent / 'tools/meituan-mcp/cities.json').read_text(encoding='utf-8'))['cities']
    known_id = known.get(clean['city_name'], {}).get('city_id')
    if city_id is not None and (type(city_id) is not int or city_id <= 0):
        raise ValueError('城市 ID 必须为正整数')
    if known_id and city_id and city_id != known_id:
        raise ValueError('城市名称与已核实的点评城市 ID 不一致')
    clean['city_id'] = city_id or known_id
    if clean['deal_keyword'] and not clean['city_id']:
        raise ValueError('请明确查询城市；未知城市需先核实点评 city_id，不默认成都或达州')
    for name, default, maximum in [('limit', 6, 10), ('menu_limit', 1, 2), ('deal_limit', 1, 2)]:
        value = request.get(name, default)
        if type(value) is not int or not (0 if name != 'limit' else 1) <= value <= maximum:
            raise ValueError(name + ' 超出允许范围')
        clean[name] = value
    return clean


def close_browsers(platforms):
    from reminder_core import mcp_client as mcp
    endpoint = mcp.MEITUAN.rsplit('/mcp', 1)[0] + '/browsers/close'
    request = urllib.request.Request(endpoint, data=json.dumps({'platforms': platforms}).encode(),
                                     headers={'Content-Type': 'application/json'}, method='POST')
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=8) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code == 409:
            return {'ok': False, 'deferred': True, 'message': '有查询或浏览器清理仍在进行，保留空闲回收处理，不强制关闭。'}
        return {'ok': False, 'error': '浏览器关闭接口未确认'}
    except (OSError, ValueError):
        return {'ok': False, 'error': '浏览器关闭未确认；服务将按空闲策略回收'}


def explore(request, *, query_fn=query_food, cleanup_fn=close_browsers, publish=True, base=BASE):
    args = validate_request(request)
    start = time.monotonic()
    packet = {'version': 1, 'request': args,
              'title': (args['city_name'] + ' · ' if args['city_name'] else '') + '美食与团购查询',
              'food_search': {}, 'menus': [], 'deals_search': {}, 'deals_details': []}
    platforms = []

    def perform_query(request):
        try:
            return query_fn(request)
        except Exception:
            return {'ok': False, 'error': '该项查询未完成，已取得结果仍保留', 'error_code': 'query_failed'}

    def food():
        result = perform_query({'tool': 'nearby_food', 'arguments': {
            'operation': 'search', 'keyword': args['food_keyword'], 'limit': args['limit']}})
        data = result.get('data') or {}
        menus = []
        if not result_ok(result):
            return {'food_search': result, 'menus': menus}
        for shop in [s for s in data.get('shops', []) if s.get('poi_id')][:args['menu_limit']]:
            # Exactly the selected ID and the search's requested location.
            location = (data.get('location') or {}).get('requested') or {}
            if 'lat' not in location or 'lng' not in location:
                break
            menu = perform_query({'tool': 'nearby_food', 'arguments': {
                'operation': 'menu', 'poi_id': shop['poi_id'], **location}})
            menu['selection'] = {'name': shop.get('name'), 'poi_id': shop['poi_id']}
            menus.append(menu)
            if not result_ok(menu):
                break
        return {'food_search': result, 'menus': menus}

    def deals():
        result = perform_query({'tool': 'dianping_deals', 'arguments': {
            'operation': 'nearby', 'keyword': args['deal_keyword'],
            'city_id': args['city_id'], 'limit': args['limit']}})
        shops = list((result.get('data') or {}).get('shops', []))
        # Prefer stores whose list actually advertises deals, then retain the
        # platform order. An absent icon never becomes a "no deals" claim.
        shops.sort(key=lambda s: not bool(s.get('hasDeal')))
        details = []
        if not result_ok(result):
            return {'deals_search': result, 'deals_details': details}
        for shop in [s for s in shops if s.get('url')][:args['deal_limit']]:
            detail = perform_query({'tool': 'dianping_deals', 'arguments': {'operation': 'shop', 'shop_url': shop['url']}})
            detail['selection'] = {'name': shop.get('name'), 'url': shop['url']}
            details.append(detail)
            if not result_ok(detail):
                break
        return {'deals_search': result, 'deals_details': details}

    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
            futures = []
            if args['food_keyword']:
                platforms.append('mt'); futures.append(('food_search', executor.submit(food)))
            if args['deal_keyword']:
                platforms.append('dp'); futures.append(('deals_search', executor.submit(deals)))
            for name, future in futures:
                try:
                    packet.update(future.result())
                except Exception:
                    packet[name] = {'error': '该平台查询未完成，其他平台结果仍保留', 'error_code': 'query_failed'}
    finally:
        try:
            packet['browser_cleanup'] = cleanup_fn(platforms)
        except Exception:
            packet['browser_cleanup'] = {'ok': False, 'error': '浏览器关闭未确认；服务将按空闲策略回收'}
    packet['timing'] = {'elapsed_ms': round((time.monotonic() - start) * 1000)}
    main = [packet[k] for k in ('food_search', 'deals_search') if packet[k]]
    outputs = main + packet['menus'] + packet['deals_details']
    packet['ok'] = bool(main) and all(result_ok(r) for r in outputs)
    packet['status'] = ('failed' if not any(result_ok(r) for r in main) else
                        'partial' if any(not result_ok(r) or (r.get('data') or {}).get('status') == 'partial'
                                         or (r.get('data') or {}).get('truncated') for r in outputs) else 'success')
    if publish:
        from app.food_views import render_food_results
        from app.chat_artifacts import ArtifactStore
        packet['artifact'] = ArtifactStore(base).create(dict(render_food_results(packet), kind='html'))
    return packet


def query_summary(result):
    """Compact receipt using the same success rule as the full packet."""
    return {
        'ok': result['ok'], 'status': result['status'], 'timing': result['timing'],
        'artifact': result.get('artifact'), 'browser_cleanup': result['browser_cleanup'],
        'counts': {
            'food_shops': len((result['food_search'].get('data') or {}).get('shops', [])),
            'deal_shops': len((result['deals_search'].get('data') or {}).get('shops', [])),
            'menus_attempted': len(result['menus']),
            'menus_read': sum(result_ok(r) for r in result['menus']),
            'deal_details_attempted': len(result['deals_details']),
            'deal_details_read': sum(result_ok(r) for r in result['deals_details']),
            'deal_details_with_offers': sum(result_ok(r) and bool(
                (r.get('data') or {}).get('coupons') or (r.get('data') or {}).get('meals'))
                for r in result['deals_details']),
        },
    }
