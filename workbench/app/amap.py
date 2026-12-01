"""Shared Amap queries, including one Web fallback for missing driving geometry."""
from __future__ import annotations

import json
import math
import urllib.error
import urllib.parse
import urllib.request

from .chat_artifacts import BASE, config, timestamp, coordinate
from core.application.chat import remaining_tool_seconds

READ_TOOLS = frozenset({
    'maps_text_search', 'maps_around_search', 'maps_search_detail', 'maps_geo', 'maps_regeocode',
    'maps_direction_driving', 'maps_direction_walking', 'maps_direction_bicycling',
    'maps_direction_transit_integrated', 'maps_distance', 'maps_weather',
})


def query(name, arguments, base=BASE, timeout=25):
    if not isinstance(arguments, dict):
        raise ValueError('高德查询参数必须为对象')
    if name == 'maps_direction_driving':
        from .driving import complete
        return complete(_query_mcp, arguments, base, timeout)
    if name == 'maps_direction_walking':
        from .driving import complete
        return complete(_query_mcp, arguments, base, timeout, kind='walking')
    if name == 'maps_direction_transit_integrated':
        from .transit import complete
        return complete(_query_mcp, arguments, base, timeout)
    return _query_mcp(name, arguments, base, timeout)


def _query_mcp(name, arguments, base=BASE, timeout=25):
    if name not in READ_TOOLS:
        raise ValueError('只支持高德只读查询工具')
    remaining = remaining_tool_seconds()
    if remaining is not None:
        if remaining <= 0:
            raise RuntimeError('本轮地图查询时间已用完')
        timeout = min(timeout, remaining)
    endpoint = config(base).get('mcp_url', '')
    parts = urllib.parse.urlsplit(endpoint)
    if parts.scheme != 'https' or parts.hostname != 'mcp.amap.com' or parts.path != '/mcp':
        raise ValueError('请在工作台 map-config.json 配置高德 HTTPS /mcp 接口')
    request = urllib.request.Request(endpoint, data=json.dumps({
        'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
        'params': {'name': name, 'arguments': arguments}}, ensure_ascii=False).encode(),
        headers={'Content-Type': 'application/json', 'Accept': 'application/json, text/event-stream'})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read(8 * 1024 * 1024 + 1)
        if len(raw) > 8 * 1024 * 1024:
            raise ValueError('高德返回的数据过大，请缩小查询范围')
        raw = raw.decode('utf-8')
        events = [line[5:].strip() for line in raw.splitlines() if line.startswith('data:')]
        payload = json.loads(events[-1] if events else raw)
        if payload.get('error') or payload.get('result', {}).get('isError'):
            raise ValueError('高德查询失败，请检查参数和 Key 权限')
        content = payload.get('result', {}).get('content', [])
        strings = [block['text'] for block in content if block.get('type') == 'text']
        data = json.loads('\n'.join(strings))
        if not isinstance(data, dict) or data.get('status') == '0' or data.get('error'):
            raise ValueError('高德查询未成功，请检查参数和 Key 权限')
        return {'tool': name, 'queried_at': timestamp(), 'data': data}
    except (urllib.error.URLError, TimeoutError, OSError):
        # urllib exceptions often include the entire URL with the API key.
        raise RuntimeError('高德服务暂时无法连接，请稍后重试') from None


def points_from_result(result):
    data = result.get('data', result)
    if 'result' in data and 'content' in data['result']:
        data = json.loads('\n'.join(b['text'] for b in data['result']['content'] if b.get('type') == 'text'))
    rows = data.get('pois') or data.get('geocodes') or []
    if isinstance(rows, dict):
        rows = [rows]
    if not rows and data.get('location'):
        rows = [data]
    points = []
    for row in rows:
        if not row.get('location'):
            continue
        def scalar(value):
            return str(value) if isinstance(value, (str, int, float)) and not isinstance(value, bool) else ''
        point = {'id': str(row.get('id') or ''),
                       'name': str(row.get('name') or row.get('formatted_address') or '地点'),
                       'location': coordinate(row['location']),
                       'address': str(row.get('address') or row.get('formatted_address') or ''),
                       'category': scalar(row.get('type')),
                       'rating': scalar(row.get('rating')), 'cost': scalar(row.get('cost')),
                       'opening_hours': scalar(row.get('open_time') or row.get('opentime2')),
                       'phone': scalar(row.get('tel') or row.get('phone')),
                       'business_area': scalar(row.get('business_area')), 'city': scalar(row.get('city'))}
        photo = row.get('photo')
        if isinstance(photo, str) and photo.startswith(('http://', 'https://')):
            from .map_schema import photo_url
            try:
                point['photos'] = [photo_url(photo)]
            except ValueError:
                pass
        points.append(point)
    return points


def search_map(arguments, base=BASE):
    keywords = arguments.get('keywords', '')
    poi_id = arguments.get('poi_id', '')
    if not poi_id and (not isinstance(keywords, str) or not keywords.strip()):
        raise ValueError('请提供地点关键词')
    scene = arguments.get('scene', 'auto')
    count = 1 if scene == 'place' or poi_id else max(1, min(int(arguments.get('limit', 6)), 8))
    city = str(arguments.get('city') or '')
    if poi_id:
        search = query('maps_search_detail', {'id': poi_id}, base)
        raw_points = points_from_result(search)
        candidates = []
    elif arguments.get('location'):
        search = query('maps_around_search', {'keywords': keywords, 'location': ','.join(map(str, coordinate(arguments['location']))),
                                            'radius': str(arguments.get('radius', 3000))}, base)
    else:
        search = query('maps_text_search', {'keywords': keywords, 'city': city}, base)
    if not poi_id:
        candidates = search['data'].get('pois', [])[:count]
        raw_points = []
    points, skipped = list(raw_points), 0
    for row in candidates:
        try:
            if row.get('location') and scene != 'place':
                result = {'pois': [row]}
            else:
                result = query('maps_search_detail', {'id': row['id']}, base)['data']
            found = points_from_result(result)
            if found:
                points.extend(found[:1])
            else:
                skipped += 1
        except (ValueError, RuntimeError, KeyError):
            skipped += 1
    if not points:
        raise ValueError('本次未取得可展示的地点坐标，请换一个更具体的关键词或城市')
    map_data = {'scene': scene, 'city': city or points[0].get('city', ''), 'source': '高德地图 MCP',
                'intent': 'position', 'queried_at': search['queried_at'], 'points': points}
    if arguments.get('user_location'):
        map_data['user_location'] = arguments['user_location']
    if arguments.get('reference') is not None:
        map_data['reference'] = arguments['reference']
    elif arguments.get('reference_location'):
        map_data['reference'] = {'name': arguments.get('reference_name') or '参照位置',
                                 'location': coordinate(arguments['reference_location']), 'kind': 'place'}
    if arguments.get('location'):
        origin = coordinate(arguments['location'])
        map_data['center'] = {'name': arguments.get('center_name') or '搜索中心', 'location': origin}
        map_data['radius_m'] = int(arguments.get('radius', 3000))
        for point in points:
            # Straight-line distance is labelled explicitly; never substitute it
            # for a walking or driving route distance.
            lng1, lat1, lng2, lat2 = map(math.radians, [*origin, *point['location']])
            a = math.sin((lat2-lat1)/2)**2 + math.cos(lat1)*math.cos(lat2)*math.sin((lng2-lng1)/2)**2
            point['distance_m'] = round(6371000 * 2 * math.asin(min(1, math.sqrt(a))))
            point['distance_kind'] = 'straight'
            point['distance'] = ('%.2f km' % (point['distance_m']/1000) if point['distance_m'] >= 1000
                                 else '%d m' % point['distance_m'])
    return {'kind': 'map', 'title': arguments.get('title') or (keywords or points[0]['name']) + ' · 地点地图',
            'summary': arguments.get('summary') or ('找到 %d 个地点，点击列表可在地图中定位。' % len(points)) +
                       ('另有 %d 个地点未取得坐标。' % skipped if skipped else ''),
            'map': map_data}
