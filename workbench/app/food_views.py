"""Reusable food-result snapshots; public projections never include coordinates."""
import json
from pathlib import Path


def _pick(value, fields):
    return {k: value[k] for k in fields if k in value} if isinstance(value, dict) else {}


def _source(result, fields):
    result = result or {}
    value = _pick(result.get('data') or {}, fields)
    value['error'] = str(result.get('error') or ('查询未完成：' + str(result.get('error_code') or 'unknown_error')
                                               if result and not result.get('ok') else ''))[:300]
    return value


def food_view_data(packet):
    request = packet.get('request') or {}
    data = {'title': packet.get('title') or '附近美食与团购',
            'city': request.get('city_name') or '指定城市',
            'food_keyword': request.get('food_keyword') or '',
            'deal_keyword': request.get('deal_keyword') or '',
            'elapsed_ms': (packet.get('timing') or {}).get('elapsed_ms')}
    search = _source(packet.get('food_search'), ['status', 'queried_at', 'location_source',
                     'location_observed_at', 'location_accuracy_m'])
    source = (packet.get('food_search') or {}).get('data') or {}
    search['shops'] = []
    for shop in source.get('shops', []):
        row = _pick(shop, ['name', 'rating', 'monthlySales', 'minOrder', 'deliveryFee',
                         'eta', 'distance', 'address', 'status', 'tags'])
        row['featured'] = [_pick(x, ['name', 'price', 'original']) for x in shop.get('featured', [])]
        search['shops'].append(row)
    data['food'] = search
    data['menus'] = []
    for result in packet.get('menus', []):
        menu = _source(result, ['status', 'queried_at', 'completeness', 'truncated'])
        raw = result.get('data') or {}
        menu['shop'] = _pick(raw.get('shop') or {}, ['name'])
        if not menu['shop'].get('name'):
            menu['shop']['name'] = (result.get('selection') or {}).get('name', '')
        menu['categories'] = []
        for cat in raw.get('categories', []):
            category = _pick(cat, ['name', 'expected_items'])
            category['items'] = [_pick(x, ['spu_id', 'name', 'price', 'sold', 'unit']) for x in cat.get('items', [])]
            menu['categories'].append(category)
        data['menus'].append(menu)
    deals = _source(packet.get('deals_search'), ['status', 'queried_at', 'location_mode'])
    source = (packet.get('deals_search') or {}).get('data') or {}
    deals['shops'] = [_pick(s, ['name', 'url', 'reviews', 'rating', 'avgPrice', 'summary']) for s in source.get('shops', [])]
    data['deals'] = deals
    data['details'] = []
    for result in packet.get('deals_details', []):
        detail = _source(result, ['name', 'url', 'status', 'queried_at', 'completeness'])
        for field in ['name', 'url']:
            if not detail.get(field):
                detail[field] = (result.get('selection') or {}).get(field, '')
        raw = result.get('data') or {}
        for field in ['coupons', 'meals']:
            detail[field] = [_pick(x, ['title', 'price', 'original', 'discount', 'tags']) for x in raw.get(field, [])]
        data['details'].append(detail)
    return data


def render_food_results(packet):
    data = food_view_data(packet)
    encoded = json.dumps(data, ensure_ascii=False, allow_nan=False)
    encoded = encoded.replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026')
    template = (Path(__file__).resolve().parents[1] / 'static' / 'food-results.html').read_text(encoding='utf-8')
    return {'title': data['title'], 'summary': '平台搜索结果、已取得的部分菜单与团购；范围、来源和未取得的信息分别标注。',
            'html': template.replace('{{FOOD_DATA}}', encoded)}
