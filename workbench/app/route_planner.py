"""One route-map request queries, assembles and ranks all applicable travel modes."""
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from pathlib import Path

from core.application.chat import remaining_tool_seconds
from core.location import read_location, preferred_location
from . import amap
from .driving import geometry, plans
from .map_schema import coordinate, relative_position, timestamp, validate_map
from .route_policy import MODE_LABELS, NoRouteError, mode, number, order_routes
from .transit import route_parts, transits, segments, buslines, walk_steps, vehicle_leg

TOOLS = {'driving': 'maps_direction_driving', 'transit': 'maps_direction_transit_integrated', 'walking': 'maps_direction_walking'}


def point(value, role, base):
    if not isinstance(value, dict):
        raise ValueError('起点和目的地必须为对象')
    value = dict(value)
    if value.get('poi_id'):
        found = amap.points_from_result(amap.query('maps_search_detail', {'id': value['poi_id']}, base))
        if len(found) != 1:
            raise ValueError('未取得唯一的目标地点，请先确认具体地点')
        value = {**value, **found[0]}
    value.update(id=role, role=role, location=coordinate(value.get('location')))
    value.setdefault('name', '起点' if role == 'origin' else '目的地')
    return value


def city_name(value, base):
    if value.get('city'):
        return str(value['city'])
    try:
        data = amap.query('maps_regeocode', {'location': ','.join(map(str, value['location']))}, base)['data']
        data = data.get('regeocode', data)
        address = data.get('addressComponent', data)
        city = address.get('city') or address.get('province')
        return city if isinstance(city, str) else ''
    except (ValueError, RuntimeError, OSError, KeyError, TypeError, AttributeError):
        return ''


def estimate(value, unit):
    if value is None:
        return ''
    if unit == 'duration':
        if value < 60:
            return '约 %g 秒' % value
        return '约 %g 分钟' % round(value/60, 1)
    return '约 %.1f 公里' % (value/1000) if value >= 1000 else '约 %g 米' % round(value)


def route_from_plan(kind, plan, result, index):
    distance, duration = number(plan.get('distance')), number(plan.get('duration'))
    route = {'id': '%s-%d' % (kind, index+1), 'name': MODE_LABELS[kind] + ('方案 %d' % (index+1) if index else ''),
        'mode': kind, 'origin_id': 'origin', 'destination_id': 'destination', 'duration_s': duration,
        'duration': estimate(duration, 'duration'), 'distance': estimate(distance, 'distance'),
        'source': result.get('source', '高德地图'), 'queried_at': result.get('queried_at', timestamp()),
        'note': '驾车为预计行驶时间；未计入未查询的等车时间。' if kind == 'driving' else '', 'steps': []}
    if kind != 'transit':
        route['path'] = geometry(plan)
        for step in (plan.get('steps') or [])[:60]:
            if isinstance(step, dict):
                route['steps'].append({'mode': MODE_LABELS[kind], 'instruction': str(step.get('instruction') or '')[:800],
                    'distance': estimate(number(step.get('distance')), 'distance'),
                    'duration': estimate(number(step.get('duration')), 'duration')})
    else:
        route['path_segments'] = route_parts(plan)
        cost = number(plan.get('cost'))
        if cost is not None:
            route['fare'] = '约 %g 元' % cost
        walking = number(plan.get('walking_distance'))
        if walking is not None:
            route['walking_distance'] = estimate(walking, 'distance')
        for segment in segments(plan):
            for step in walk_steps(segment):
                route['steps'].append({'mode': '步行', 'instruction': str(step.get('instruction') or '')[:800],
                    'distance': estimate(number(step.get('distance')), 'distance')})
            choices = buslines(segment)
            for line in choices[:1]:
                route['steps'].append({'mode': '公交/地铁', 'line': str(line.get('name') or '')[:120],
                    'from': str((line.get('departure_stop') or {}).get('name') or '')[:120],
                    'to': str((line.get('arrival_stop') or {}).get('name') or '')[:120]})
            for field, label in (('railway', '铁路'), ('taxi', '出租车')):
                leg = vehicle_leg(segment, field)
                if leg:
                    route['steps'].append({'mode': label, 'line': str(leg.get('name') or label)[:120],
                        'from': str((leg.get('departure_stop') or {}).get('name') or '')[:120],
                        'to': str((leg.get('arrival_stop') or {}).get('name') or '')[:120]})
        route['steps'] = route['steps'][:60]
        if any(part['mode'] in ('railway', 'taxi') for part in route['path_segments']):
            route['name'] = '公共交通组合' + ('方案 %d' % (index+1) if index else '')
        if result.get('warning'):
            route['note'] = result['warning'][:1200]
    if result.get('warning') and result['warning'] not in route['note']:
        route['note'] = (route['note'] + '\n' + result['warning'])[:1600].strip()
    return route, distance


def plan_routes(arguments, base):
    if not isinstance(arguments, dict):
        raise ValueError('路线比较参数必须为对象')
    preferred = mode(arguments.get('preferred_mode', ''))
    if preferred and preferred not in TOOLS:
        raise ValueError('优先方式必须为 driving/transit/walking')
    requested = arguments.get('modes', list(TOOLS))
    if not isinstance(requested, list) or not requested or len(requested) > 3:
        raise ValueError('modes 必须为非空的交通方式列表')
    requested = list(dict.fromkeys(mode(item) for item in requested))
    if any(kind not in TOOLS for kind in requested) or preferred and preferred not in requested:
        raise ValueError('交通方式或优先方式与查询范围不一致')
    limit = number(arguments.get('walking_limit_m', 3000))
    if limit is None:
        raise ValueError('步行展示上限必须为非负米数')
    destination = point(arguments.get('destination'), 'destination', base)
    data = {'intent': 'travel', 'scene': 'route', 'preferred_mode': preferred, 'points': [destination],
            'focus_id': 'destination', 'routes': [], 'mode_results': [], 'source': '高德地图路线比较', 'queried_at': timestamp()}
    origin = arguments.get('origin')
    if origin is None:
        explicit = arguments.get('user_location')
        if explicit is not None and explicit not in ('phone', 'computer'):
            raise ValueError('定位来源必须为 phone 或 computer')
        path = Path(base)/'reminder.sqlite3'
        if explicit:
            # An explicit device choice is authoritative; do not silently switch devices.
            status = read_location(path, kind=explicit)
            reason = status['reason']
            status = dict(status, kind=explicit) if status['usable'] else None
        else:
            # User-stated origin wins above; otherwise phone first, then computer.
            status = preferred_location(path)
            reason = '手机和电脑位置都不可用或已过期。'
        if status is None:
            data.update(scene='place', location_note='暂时无法取得有效定位：' + reason + '请告诉我起点，或打开定位页更新位置。',
                        location_device=explicit or 'phone')
            return {'kind': 'map', 'title': arguments.get('title') or '路线查询', 'map': validate_map(data)}
        device = status['kind']
        fix = status['fix']
        origin = {'name': '我的位置（%s最近定位）' % ('手机' if device == 'phone' else '电脑'),
            'location': [fix['longitude'], fix['latitude']], 'details': [
                {'label': '定位时间', 'value': fix['observed_at']}, {'label': '定位精度', 'value': '约 %g 米' % fix['accuracy_m']}]}
    origin = point(origin, 'origin', base)
    data['points'].insert(0, origin)
    # Cities belong to their respective endpoints; never silently reuse a
    # destination city as the origin city for an intercity journey.
    origin_city = (arguments.get('city') or city_name(origin, base)) if 'transit' in requested else ''
    destination_city = (arguments.get('cityd') or city_name(destination, base)) if 'transit' in requested else ''
    inputs = {kind: {'origin': ','.join(map(str, origin['location'])),
                     'destination': ','.join(map(str, destination['location']))} for kind in TOOLS}
    inputs['transit'].update(city=origin_city, cityd=destination_city)
    for key in ('date', 'time'):
        if arguments.get(key):
            inputs['transit'][key] = arguments[key]
    explicit_walk = preferred == 'walking' or requested == ['walking']
    skip_walk = relative_position(origin['location'], destination['location'])[0] > limit and not explicit_walk
    def run(kind):
        if kind == 'walking' and skip_walk:
            return {'mode': kind, 'status': 'skipped', 'reason': '步行距离较远，已省略独立步行方案。'}, []
        if kind == 'transit' and (not origin_city or not destination_city):
            return {'mode': kind, 'status': 'failed', 'reason': '公交起终点城市未确认，暂未查询公交。'}, []
        if remaining_tool_seconds() is not None and remaining_tool_seconds() <= 0:
            return {'mode': kind, 'status': 'failed', 'reason': MODE_LABELS[kind]+'查询时间不足。'}, []
        try:
            result = amap.query(TOOLS[kind], inputs[kind], base, timeout=25)
            options = transits(result.get('data')) if kind == 'transit' else plans(result.get('data'))
            if not options:
                return {'mode': kind, 'status': 'no_route', 'reason': MODE_LABELS[kind]+'暂无可用方案。'}, []
            routes = []
            for i, option in enumerate(options[:12]):
                route, distance = route_from_plan(kind, option, result, i)
                if kind == 'walking' and distance is not None and distance > limit and not explicit_walk:
                    continue
                routes.append(route)
            if not routes:
                return {'mode': kind, 'status': 'skipped', 'reason': '步行路线超过 %g 公里，已省略独立步行方案。' % (limit/1000)}, []
            # Each mode contributes its shortest returned estimate. Preserve
            # its geometry and metrics as a single plan, rather than crowding
            # out other modes with several bus alternatives.
            selected = order_routes(routes)[0]
            selected['name'] = ('公共交通组合' if kind == 'transit' and any(
                part['mode'] in ('railway', 'taxi') for part in selected['path_segments']) else MODE_LABELS[kind])
            return {'mode': kind, 'status': 'available', 'reason': ''}, [selected]
        except NoRouteError:
            return {'mode': kind, 'status': 'no_route', 'reason': MODE_LABELS[kind]+'暂无可用方案。'}, []
        except (ValueError, RuntimeError, OSError, KeyError, TypeError):
            # Provider exception messages may contain query URLs and keys.
            return {'mode': kind, 'status': 'failed', 'reason': MODE_LABELS[kind]+'暂未查询成功，已保留其他可用方案。'}, []
    with ThreadPoolExecutor(max_workers=3, thread_name_prefix='map-route') as pool:
        futures = [pool.submit(copy_context().run, run, kind) for kind in TOOLS if kind in requested]
        for future in futures:
            state, routes = future.result()
            data['mode_results'].append(state)
            data['routes'].extend(routes)
    normalized = validate_map(data)
    for state in normalized['mode_results']:
        routes = [r for r in normalized['routes'] if r['mode'] == state['mode']]
        if routes:
            state['status'] = ('available' if all(r['geometry_status'] == 'available' for r in routes)
                               else 'partial' if any(r['geometry_status'] != 'unavailable' for r in routes) else 'summary')
    return {'kind': 'map', 'title': arguments.get('title') or destination['name']+' · 出行路线比较',
            'summary': '展示已取得的出行方案；按预计用时排序，可点击切换。', 'map': normalized}
