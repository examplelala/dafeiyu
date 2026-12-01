#!/usr/bin/env python3
"""Collect nearby beef meals and verify their selected combinations with MCP pricing.

No orders, coupon claims or notifications. Runtime notification state is committed
atomically with the workbench task result, never during collection.
"""
from __future__ import annotations
import datetime as dt
import json
import math
import re
import sys
from mcd_client import Client

DEFAULT_CONFIG = {'latitude': 30.749596, 'longitude': 103.930755,
                  'radius_m': 1500, 'threshold': 24.0, 'max_stores': 4, 'location_mode': 'fixed'}


def validate_config(config=None):
    values = DEFAULT_CONFIG | (config or {})
    if set(values) != set(DEFAULT_CONFIG):
        raise ValueError('未知的麦当劳检查配置')
    for key, low, high in [('latitude', -90, 90), ('longitude', -180, 180),
                           ('radius_m', 1, 10000), ('threshold', 1, 100), ('max_stores', 1, 10)]:
        value = values[key]
        if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
            raise ValueError('麦当劳检查配置无效：' + key)
    if type(values['max_stores']) is not int:
        raise ValueError('max_stores 必须为整数')
    if values['location_mode'] not in ('fixed', 'mobile'):
        raise ValueError('位置模式无效')
    return values


def state_key(config):
    # GPS jitter must not turn a persistent deal into a fresh alert every day.
    value = {k: v for k, v in config.items() if k not in ('latitude', 'longitude')} if config.get('location_mode') == 'mobile' else config
    return json.dumps(value, sort_keys=True)


def is_beef(name):
    # 海陆双全 is in the official chicken category; its name does not prove beef.
    return (any(k in name for k in ('牛肉', '牛堡', '双吉', '吉士汉堡', '巨无霸', '安格斯'))
            and not any(k in name for k in ('鸡', '牛奶', '奶昔')))


def diff_price(choice):
    raw = choice.get('diffPrice')
    if not isinstance(raw, str):
        raise ValueError('选项缺少差价')
    match = re.fullmatch(r'\s*([+-]?)\s*[¥￥]?\s*(\d+(?:\.\d+)?)\s*', raw)
    if not match:
        raise ValueError('选项差价无法确认')
    return float((match[1] or '+') + match[2])


def combinations(detail):
    rounds = detail.get('rounds') or []
    if len(rounds) < 2:
        return []
    # Only handle unambiguous one-choice rounds; do not guess multi-person combos.
    if any(r.get('quantity', 1) != 1 or not r.get('choices') for r in rounds):
        return []
    mains = [c for c in rounds[0]['choices'] if is_beef(c.get('name', ''))]
    result = []
    for main in mains:
        selected = [main]
        for row in rounds[1:]:
            choices = row['choices']
            preferred = [c for c in choices if any(k in c.get('name', '') for k in ('中薯', '薯条中', '可乐中杯', '中可乐'))]
            selected.append(min(preferred or choices, key=diff_price))
        if not all(c.get('code') and r.get('id') is not None for r, c in zip(rounds, selected)):
            continue
        result.append({'beef': main['name'], 'components': [c['name'] for c in selected],
                       'difference': sum(diff_price(c) for c in selected),
                       'roundList': [{'round': str(r['id']), 'comboItemList': [{'code': str(c['code']), 'quantity': 1}]}
                                     for r, c in zip(rounds, selected)]})
    return result


def quote(client, store_code, code, combo=None):
    item = {'productCode': str(code), 'quantity': 1}
    if combo:
        item['roundList'] = combo['roundList']
    data = client.call('calculate-price', {'storeCode': store_code, 'orderType': 1, 'beType': 1, 'items': [item]})
    # 0 is a known API failure mode for malformed selections, never a free meal.
    cents = data.get('price')
    products = data.get('productList') or []
    if (type(cents) is not int or cents <= 0 or not products
            or not any(str(p.get('productCode')) == str(code) and p.get('quantity') == 1
                       and isinstance(p.get('subtotal'), (int, float)) and p['subtotal'] > 0 for p in products)):
        raise ValueError('核价结果不完整或金额为零')
    return round(cents / 100, 2)


def evaluate_store(store, cfg, client):
    menu = client.call('query-meals', {'storeCode': store['storeCode'], 'orderType': 1, 'beType': 1})
    table = menu.get('meals')
    if not isinstance(table, dict) or not table:
        raise ValueError('菜单为空，不能判定优惠消失')
    deals, alternatives, errors = [], [], []
    for code, meal in table.items():
        name = meal.get('name') or ''
        try:
            base = float(meal.get('currentPrice'))
            if not math.isfinite(base) or base <= 0:
                continue
        except (TypeError, ValueError):
            continue
        if meal.get('productType') in (2, 3, 7) and base <= cfg['threshold'] + 10:
            try:
                detail = client.call('query-meal-detail', {'storeCode': store['storeCode'], 'orderType': 1, 'beType': 1, 'code': str(code)})
                for combo in combinations(detail):
                    if base + combo['difference'] >= cfg['threshold']:
                        continue
                    price = quote(client, store['storeCode'], code, combo)
                    if price < cfg['threshold']:
                        deals.append({'code': str(code), 'name': name, 'beef': combo['beef'], 'price': price,
                                      'components': combo['components'], 'storeCode': store['storeCode'],
                                      'store': store['name'], 'distance': store['distance']})
            except Exception as exc:
                errors.append({'code': str(code), 'error': str(exc)})
        elif is_beef(name) and base < cfg['threshold']:
            alternatives.append({'name': name, 'price': base, 'store': store['name']})
    return deals, alternatives, errors


def collect(config=None, client=None, trace=lambda *a, **kw: None):
    cfg = validate_config(config)
    client = client or Client()
    step = trace('查询附近麦当劳门店', 'running')
    raw = client.call('query-nearby-stores', {'beType': 1, 'searchType': 3, 'latitude': cfg['latitude'], 'longitude': cfg['longitude']})
    if not isinstance(raw, list):
        raise ValueError('附近门店响应格式无效')
    stores = []
    for row in raw:
        distance = row.get('distance')
        if isinstance(distance, (int, float)) and 0 <= distance <= cfg['radius_m'] and row.get('storeCode'):
            stores.append({'storeCode': str(row['storeCode']), 'name': row.get('storeName', ''),
                           'distance': distance, 'open': row.get('businessStatus') is True})
    stores.sort(key=lambda s: s['distance'])
    trace('查询附近麦当劳门店', data={'stores': len(stores)}, step_id=step)
    deals, alternatives, errors, successful = [], [], [], []
    open_stores = [store for store in stores if store['open']]
    for store in open_stores[:cfg['max_stores']]:
        step = trace('查询菜单并核价', 'running', {'store': store['name']})
        try:
            found, others, failures = evaluate_store(store, cfg, client)
            deals.extend(found)
            alternatives.extend(others)
            errors.extend({'store': store['name'], **e} for e in failures)
            if not failures:
                successful.append(store['storeCode'])
            trace('查询菜单并核价', 'failed' if failures else 'completed',
                  {'store': store['name'], 'deals': len(found), 'errors': failures}, step_id=step)
        except Exception as exc:
            errors.append({'store': store['name'], 'error': str(exc)})
            trace('查询菜单并核价', 'failed', {'error': str(exc)}, step_id=step)
    if not successful and errors:
        raise RuntimeError('附近门店未能完成检查：' + errors[0]['error'])
    # Different product codes can sell the same combination; show it once per store.
    unique = {}
    for deal in sorted(deals, key=lambda d: (d['price'], d['distance'])):
        unique.setdefault((deal['storeCode'], signature(deal)), deal)
    return {'deals': list(unique.values()), 'alternatives': alternatives, 'stores': stores,
            'successful_stores': successful, 'errors': errors, 'config': cfg,
            'checked_at': dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).isoformat(timespec='seconds')}


def result_summary(result):
    """Describe the work that actually ran, including historical collected results."""
    if result.get('status') == 'skipped':
        return result.get('summary') or '本次未执行附近优惠查询。'
    if result.get('hit') and result.get('message'):
        message = result['message']
        if result.get('errors'):
            message += '\n部分门店查询未完成，详情见执行记录。'
        return message
    stores = result.get('stores') or []
    checked = len(result.get('successful_stores') or [])
    deals = result.get('deals') or []
    errors = result.get('errors') or []
    config = result.get('config') or DEFAULT_CONFIG
    if checked:
        if deals:
            summary = '已检查 %d 家营业门店，查到 %d 个低于 %.0f 元的牛肉套餐，未出现新组合或更低价格。' % (checked, len(deals), config['threshold'])
        else:
            summary = '已检查 %d 家营业门店，未查到低于 %.0f 元的牛肉套餐。' % (checked, config['threshold'])
        if errors:
            summary += '部分查询未完成，详情见执行记录。'
        return summary
    if errors:
        return '门店查询未完整完成，暂时无法判断优惠，详情见执行记录。'
    if stores:
        return '附近找到 %d 家门店，当前均未营业，本次未查询菜单或核价。' % len(stores)
    return '附近 %.1f 公里内未查到麦当劳门店，本次未查询菜单或核价。' % (config['radius_m'] / 1000)


def signature(deal):
    return '|'.join(deal['components'])


def notification(result, previous):
    """Pure decision. Preserve unobserved stores and lowest price while a deal persists."""
    if result['config'].get('location_mode') == 'mobile':
        nearby = {s['storeCode'] for s in result['stores']}
        previous = {code: value for code, value in previous.items() if code in nearby}
    active = dict(previous)
    observed = set(result['successful_stores'])
    for code in observed:
        active[code] = {}
    for deal in result['deals']:
        code, key = deal['storeCode'], signature(deal)
        if code not in observed:
            continue
        old = previous.get(code, {}).get(key)
        price = deal['price']
        active[code][key] = min(price, old) if old is not None else price
    # One identical combination in several nearby stores is one recommendation.
    old_prices = {}
    for store in previous.values():
        for key, price in store.items():
            old_prices[key] = min(price, old_prices.get(key, price))
    fresh = {}
    for deal in sorted(result['deals'], key=lambda d: (d['price'], d['distance'])):
        key = signature(deal)
        if deal['storeCode'] in observed and (key not in old_prices or deal['price'] < old_prices[key] - 0.001):
            fresh.setdefault(key, deal)
    rows = list(fresh.values())
    message = ''
    if rows:
        lines = ['🍔 附近有低于 %.0f 元的牛肉套餐' % result['config']['threshold']]
        for deal in rows[:3]:
            lines.append('%.2f 元｜%s｜%s · 约 %d 米' % (deal['price'], ' + '.join(deal['components']), deal['store'], deal['distance']))
        lines.append('到店自取核价，未领券或下单；最终以结账页为准。买不买由你决定。')
        message = '\n'.join(lines)
    return {**result, 'hit': bool(rows), 'message': message, 'new_deals': rows}, active


def main():
    try:
        result = collect()
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        print('麦当劳检查失败：' + str(exc), file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
