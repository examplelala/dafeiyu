"""Scene-aware map data shared by tools, CLI publishing and historic exhibits."""
import datetime as dt
import math
import urllib.parse
from .route_policy import duration_seconds, mode, number, order_routes, MODE_LABELS

SCENES = ('auto', 'place', 'explore', 'route', 'itinerary')


def relative_position(origin, destination):
    """Approximate great-circle distance and bearing, never a road estimate."""
    lng1, lat1, lng2, lat2 = map(math.radians, [*origin, *destination])
    delta = lng2 - lng1
    a = math.sin((lat2-lat1)/2)**2 + math.cos(lat1)*math.cos(lat2)*math.sin(delta/2)**2
    distance = 6371000 * 2 * math.asin(min(1, math.sqrt(a)))
    bearing = math.degrees(math.atan2(math.sin(delta)*math.cos(lat2),
        math.cos(lat1)*math.sin(lat2)-math.sin(lat1)*math.cos(lat2)*math.cos(delta))) % 360
    direction = ('北', '东北', '东', '东南', '南', '西南', '西', '西北')[int((bearing+22.5)//45) % 8]
    return distance, direction


def reference_point(value):
    if not isinstance(value, dict):
        raise ValueError('距离参照点必须为对象')
    kind = value.get('kind', 'place')
    if kind not in ('place', 'user'):
        raise ValueError('参照点 kind 必须为 place 或 user')
    result = {'name': text(value.get('name') or ('我的位置' if kind == 'user' else '参照位置'), 120),
              'location': coordinate(value.get('location')), 'kind': kind,
              'observed_at': text(value.get('observed_at', ''), 80)}
    if result['observed_at']:
        try:
            observed = dt.datetime.fromisoformat(result['observed_at'].replace('Z', '+00:00'))
            if observed.tzinfo is None:
                raise ValueError()
        except ValueError:
            raise ValueError('定位时间必须为带时区的 ISO 时间') from None
    if 'accuracy_m' in value:
        accuracy = value['accuracy_m']
        if isinstance(accuracy, bool) or not isinstance(accuracy, (int, float)) or not math.isfinite(accuracy) or accuracy <= 0:
            raise ValueError('定位精度必须为正有限数字')
        result['accuracy_m'] = accuracy
    return result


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
    # Missing intent is supported when reopening historic exhibits. New
    # publications supply position by default in ArtifactStore.create().
    intent = data.get('intent', 'travel' if data.get('routes') or data.get('scene') == 'route' else 'position')
    if intent not in ('position', 'travel'):
        raise ValueError('地图 intent 必须为 position 或 travel')
    raw_points = rows(data.get('points', []), 100, '地点')
    if not raw_points:
        raise ValueError('地图需要 1–100 个带坐标的地点')
    result = {key: text(data.get(key, default), limit) for key, default, limit in (
        ('city', '', 80), ('source', '高德地图', 120), ('queried_at', timestamp(), 80))}
    result.update(intent=intent, points=[], routes=[], days=[], location_note=text(data.get('location_note', ''), 400))
    device = data.get('location_device', '')
    if device not in ('', 'phone', 'computer'):
        raise ValueError('location_device 必须为 phone 或 computer')
    if device:
        result['location_device'] = device
    preferred = mode(text(data.get('preferred_mode', ''), 40))
    if preferred and preferred not in MODE_LABELS:
        raise ValueError('preferred_mode 必须为 driving/transit/walking/cycling')
    result.update(preferred_mode=preferred, route_notice=text(data.get('route_notice', ''), 1600))
    result['mode_results'] = []
    for item in rows(data.get('mode_results', []), 8, '交通方式状态'):
        status = text(item.get('status', ''), 40)
        kind = mode(text(item.get('mode', ''), 40))
        if kind not in MODE_LABELS or status not in ('available', 'partial', 'summary', 'no_route', 'failed', 'skipped'):
            raise ValueError('交通方式状态无效')
        result['mode_results'].append({'mode': kind, 'status': status, 'reason': text(item.get('reason', ''), 400)})
    reference = reference_point(data['reference']) if data.get('reference') is not None else None
    if reference:
        result['reference'] = reference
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
        if intent == 'position':
            normalized['travel_time'] = ''
            if normalized['distance_kind'] != 'straight':
                normalized['distance'] = ''
                normalized.pop('distance_m', None)
        if reference:
            distance, direction = relative_position(reference['location'], normalized['location'])
            normalized.update(distance_m=round(distance), distance_kind='straight',
                distance=('约 %.1f 公里' % (distance/1000) if distance >= 1000 else '约 %d 米' % (round(distance/10)*10)),
                distance_reference=reference['name'], direction=direction if distance > max(10, reference.get('accuracy_m', 0)) else '')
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
    for index, route in enumerate(rows(data.get('routes', []) if intent == 'travel' else [], 12, '路线')):
        path = route.get('path', [])
        if isinstance(path, str):
            path = path.split(';') if path.strip() else []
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
        normalized['mode'] = mode(normalized['mode'], normalized['name'])
        seconds = number(route.get('duration_s')) if 'duration_s' in route else duration_seconds(normalized['duration'])
        if 'duration_s' in route and route['duration_s'] is not None and seconds is None:
            raise ValueError('duration_s 必须为非负有限秒数')
        normalized['duration_s'] = seconds
        normalized['path_segments'] = []
        for part in rows(route.get('path_segments', []), 200, '分段轨迹'):
            geometry = part.get('path', [])
            if isinstance(geometry, str):
                geometry = geometry.split(';') if geometry.strip() else []
            if not isinstance(geometry, list) or len(geometry) == 1 or len(geometry) > 20000:
                raise ValueError('分段轨迹需要零个或 2–20000 个坐标')
            normalized['path_segments'].append({'name': text(part.get('name', ''), 200),
                'mode': text(part.get('mode', ''), 40), 'path': [coordinate(p) for p in geometry]})
        parts = normalized['path_segments']
        if parts:
            normalized['path'] = []  # Never connect independent legs across a missing segment.
            count = sum(bool(part['path']) for part in parts)
            state = 'available' if count == len(parts) else 'partial' if count else 'unavailable'
        else:
            state = 'available' if normalized['path'] else 'unavailable'
        normalized['geometry_status'] = state
        if state == 'partial' and '部分' not in normalized['note']:
            normalized['note'] = (normalized['note'] + '\n' if normalized['note'] else '') + '仅部分路段有真实轨迹；缺失路段不连线。'
        for key, limit in (('source', 120), ('queried_at', 80)):
            normalized[key] = text(route.get(key, ''), limit)
        for step in rows(route.get('steps', []), 60, '出行步骤'):
            normalized['steps'].append({key: text(step.get(key, ''), limit) for key, limit in (
                ('mode', 40), ('instruction', 800), ('line', 120), ('from', 120), ('to', 120),
                ('distance', 60), ('duration', 60))})
        result['routes'].append(normalized)
    result['routes'] = order_routes(result['routes'], preferred)
    notices = [result['route_notice']] if result['route_notice'] else []
    for item in result['mode_results']:
        if item['status'] in ('failed', 'no_route', 'skipped') and item['reason'] and item['reason'] not in '\n'.join(notices):
            notices.append(item['reason'])
    if preferred and not any(route['mode'] == preferred for route in result['routes']):
        message = ('未取得可展示的%s方案，已按预计用时展示现有方案。' if result['routes']
                   else '未取得可展示的%s方案，暂时没有可用路线，已保留确认的地点。') % MODE_LABELS[preferred]
        if message not in '\n'.join(notices):
            notices.append(message)
    result['route_notice'] = '\n'.join(notices)[:1600]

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
    if scene == 'auto' or (intent == 'position' and scene == 'route'):
        scene = ('itinerary' if result['days'] else 'route' if result['routes']
                 else 'explore' if center or len(raw_points) > 1 else 'place')
    if scene == 'itinerary' and not result['days']:
        raise ValueError('行程模式需要 days，明确站点顺序')
    result['scene'] = scene
    return result
