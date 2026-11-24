"""Scene-aware map data shared by tools, CLI publishing and historic exhibits."""
import datetime as dt
import math
import urllib.parse

SCENES = ('auto', 'place', 'explore', 'route', 'itinerary')


def timestamp():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')


def text(value, limit=500):
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError('展示文字必须是字符串且不超过 %d 字' % limit)
    return value


def coordinate(value):
    if isinstance(value, str):
        value = value.split(',')
    if not isinstance(value, (list, tuple)) or len(value) != 2 or any(isinstance(n, bool) for n in value):
        raise ValueError('坐标应为 [经度, 纬度] 或 "经度,纬度"')
    try:
        lng, lat = (float(n) for n in value)
    except (ValueError, TypeError):
        raise ValueError('坐标必须是数字') from None
    if not all(math.isfinite(n) for n in (lng, lat)) or not -180 <= lng <= 180 or not -90 <= lat <= 90:
        raise ValueError('经纬度超出范围')
    return [lng, lat]


def rows(value, limit, label):
    if not isinstance(value, list) or len(value) > limit or any(not isinstance(row, dict) for row in value):
        raise ValueError('%s 必须为对象列表，最多 %d 条' % (label, limit))
    return value


def details(value):
    return [{'label': text(row.get('label', ''), 60), 'value': text(row.get('value', ''), 500)}
            for row in rows(value, 20, '补充信息')]


def photo_url(value):
    value = text(value, 2000)
    parsed = urllib.parse.urlsplit(value)
    host = (parsed.hostname or '').lower()
    if (parsed.scheme not in ('http', 'https') or parsed.username or parsed.password
            or not any(host == domain or host.endswith('.' + domain)
                       for domain in ('amap.com', 'autonavi.com', 'amap.cn'))):
        raise ValueError('地点照片只支持高德图片地址')
    return urllib.parse.urlunsplit(('https', parsed.netloc, parsed.path, parsed.query, ''))


def validate_map(data):
    if not isinstance(data, dict):
        raise ValueError('地图数据必须为对象')
    raw_points = rows(data.get('points', []), 100, '地点')
    if not raw_points:
        raise ValueError('地图需要 1–100 个带坐标的地点')
    result = {key: text(data.get(key, default), limit) for key, default, limit in (
        ('city', '', 80), ('source', '高德地图', 120), ('queried_at', timestamp(), 80))}
    result.update(points=[], routes=[], days=[])
    point_ids = set()
    for index, point in enumerate(raw_points):
        normalized = {key: text(point.get(key, ''), limit) for key, limit in (
            ('name', 120), ('address', 300), ('category', 80), ('note', 1600), ('group', 60),
            ('rating', 40), ('cost', 80), ('opening_hours', 400), ('phone', 120),
            ('business_area', 120), ('city', 80), ('distance', 80), ('travel_time', 80))}
        identifier = text(point.get('id') or 'point-%d' % (index + 1), 100)
        if identifier in point_ids:
            raise ValueError('地点 id 不能重复；行程中可多次引用同一地点')
        point_ids.add(identifier)
        role = text(point.get('role', ''), 40)
        role = {'起点': 'origin', '终点': 'destination', '中心': 'center', '中心点': 'center',
                '途经': 'stop', '途经点': 'stop', 'start': 'origin', 'end': 'destination'}.get(role, role)
        if role not in ('', 'origin', 'destination', 'center', 'stop'):
            raise ValueError('地点 role 不支持此值')
        photos = point.get('photos', [])
        if not isinstance(photos, list) or len(photos) > 6:
            raise ValueError('每个地点最多 6 张照片')
        normalized.update(id=identifier, role=role, location=coordinate(point.get('location')),
                          photos=[photo_url(p) for p in photos], details=details(point.get('details', [])),
                          distance_kind=text(point.get('distance_kind', ''), 40))
        if 'distance_m' in point:
            distance = point['distance_m']
            if isinstance(distance, bool) or not isinstance(distance, (int, float)) or not math.isfinite(distance) or distance < 0:
                raise ValueError('地点 distance_m 必须为非负有限数字')
            normalized['distance_m'] = distance
        result['points'].append(normalized)

    def point_ref(value):
        value = text(value, 100)
        if value and value not in point_ids:
            raise ValueError('引用的地点不存在：' + value)
        return value

    result['focus_id'] = point_ref(data.get('focus_id', '')) or result['points'][0]['id']
    center = data.get('center')
    if center is None:
        center = next(({'location': p['location'], 'name': p['name']} for p in result['points'] if p['role'] == 'center'), None)
    if center is not None:
        if not isinstance(center, dict):
            raise ValueError('周边中心点必须为对象')
        result['center'] = {'location': coordinate(center.get('location')), 'name': text(center.get('name', '中心地点'), 120)}
    radius = data.get('radius_m')
    if radius is not None:
        if not isinstance(radius, int) or isinstance(radius, bool) or not 1 <= radius <= 50000 or not center:
            raise ValueError('周边 radius_m 需要中心点，且必须为 1–50000 米的整数')
        result['radius_m'] = radius

    route_ids = set()
    for index, route in enumerate(rows(data.get('routes', []), 12, '路线')):
        path = route.get('path', [])
        if isinstance(path, str):
            path = path.split(';')
        if not isinstance(path, list) or len(path) == 1 or len(path) > 20000:
            raise ValueError('路线有路径时需要 2–20000 个坐标；无路径时可省略 path 展示出行信息')
        normalized = {key: text(route.get(key, default), limit) for key, default, limit in (
            ('name', '路线', 120), ('mode', '', 40), ('distance', '', 60), ('duration', '', 60),
            ('note', '', 1600), ('fare', '', 60), ('walking_distance', '', 60), ('group', '', 60))}
        identifier = text(route.get('id') or 'route-%d' % (index + 1), 100)
        if identifier in route_ids:
            raise ValueError('路线 id 不能重复')
        route_ids.add(identifier)
        origin = route.get('origin_id', '')
        destination = route.get('destination_id', '')
        # Historic two-point maps have an unambiguous pair. Never guess a pair
        # for a multi-destination comparison.
        if len(result['points']) == 2 and not origin and not destination:
            origin, destination = (p['id'] for p in result['points'])
        normalized.update(id=identifier, origin_id=point_ref(origin), destination_id=point_ref(destination),
                          path=[coordinate(p) for p in path], steps=[])
        for step in rows(route.get('steps', []), 60, '出行步骤'):
            normalized['steps'].append({key: text(step.get(key, ''), limit) for key, limit in (
                ('mode', 40), ('instruction', 800), ('line', 120), ('from', 120), ('to', 120),
                ('distance', 60), ('duration', 60))})
        result['routes'].append(normalized)

    day_ids = set()
    for index, day in enumerate(rows(data.get('days', []), 30, '行程日期')):
        identifier = text(day.get('id') or 'day-%d' % (index + 1), 60)
        if identifier in day_ids:
            raise ValueError('行程日期 id 不能重复')
        day_ids.add(identifier)
        normalized = {key: text(day.get(key, default), limit) for key, default, limit in (
            ('label', '第 %d 天' % (index + 1), 80), ('date', '', 80), ('summary', '', 800),
            ('duration', '', 80), ('distance', '', 80), ('cost', '', 80))}
        normalized.update(id=identifier, stops=[])
        for stop in rows(day.get('stops', []), 100, '行程站点'):
            ref = point_ref(stop.get('point_id', ''))
            if not ref:
                raise ValueError('行程站点需要 point_id')
            normalized['stops'].append({'point_id': ref, **{key: text(stop.get(key, ''), limit)
                for key, limit in (('time', 80), ('duration', 80), ('note', 800))}})
        if not normalized['stops']:
            raise ValueError('每个行程日期至少需要一个站点')
        result['days'].append(normalized)

    for route in result['routes']:
        if result['days'] and route['group'] and route['group'] not in day_ids:
            raise ValueError('路线 group 应引用行程日期 id')
    weather = data.get('weather')
    if weather is not None:
        if not isinstance(weather, dict):
            raise ValueError('天气信息必须为对象')
        result['weather'] = {'title': text(weather.get('title', '天气'), 120),
                             'summary': text(weather.get('summary', ''), 500),
                             'details': details(weather.get('details', []))}
    scene = data.get('scene', 'auto')
    if scene not in SCENES:
        raise ValueError('地图 scene 必须为 auto/place/explore/route/itinerary')
    if scene == 'auto':
        scene = ('itinerary' if result['days'] else 'route' if result['routes']
                 else 'explore' if center or len(raw_points) > 1 else 'place')
    if scene == 'itinerary' and not result['days']:
        raise ValueError('行程模式需要 days，明确站点顺序')
    result['scene'] = scene
    return result
