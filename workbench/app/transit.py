"""Complete transit geometry with one Web fallback, mirroring driving."""
from __future__ import annotations

import json
import copy
import time
import urllib.parse
import urllib.request

from core.application.chat import remaining_tool_seconds
from .driving import path_points
from .location_conversion import web_key
from .map_schema import coordinate, timestamp
from .route_policy import NoRouteError

MAX_BYTES = 8 * 1024 * 1024
TOOL = 'maps_direction_transit_integrated'
WEB_PARAMETERS = frozenset(('origin', 'destination', 'city', 'cityd',
    'strategy', 'nightflag', 'date', 'time', 'extensions', 'output'))


def transits(data):
    route = data.get('route', data) if isinstance(data, dict) else {}
    if not isinstance(route, dict):
        return []
    rows = route.get('transits')
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def segments(transit):
    rows = transit.get('segments')
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def buslines(segment):
    bus = segment.get('bus')
    rows = bus.get('buslines') if isinstance(bus, dict) else None
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def walk_steps(segment):
    walking = segment.get('walking')
    rows = walking.get('steps') if isinstance(walking, dict) else None
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def has_path(value):
    try:
        path_points(value)
        return True
    except ValueError:
        return False


def vehicle_leg(segment, field):
    """Provider rail/taxi placeholders can contain only empty arrays."""
    leg = segment.get(field)
    def populated(value):
        if isinstance(value, dict):
            return any(populated(item) for item in value.values())
        if isinstance(value, list):
            return any(populated(item) for item in value)
        return value not in (None, '', 0, '0', '0.0', False)
    return leg if isinstance(leg, dict) and populated(leg) else None


def route_parts(transit):
    """Keep leg boundaries, including rail/taxi legs with no drawable geometry."""
    result = []
    def add(name, mode, value=None):
        try:
            path = path_points(value)
        except ValueError:
            path = []
        result.append({'name': str(name or mode)[:200], 'mode': mode, 'path': path})
    for segment in segments(transit):
        walking = segment.get('walking')
        steps = walk_steps(segment)
        if steps:
            for step in steps:
                if step.get('polyline') or str(step.get('distance') or '0') not in ('0', '0.0'):
                    add(step.get('instruction') or '步行接驳', 'walking', step.get('polyline'))
        elif isinstance(walking, dict) and str(walking.get('distance') or '0') not in ('0', '0.0'):
            add('步行接驳', 'walking')
        lines = buslines(segment)
        if lines:
            line = lines[0]  # Alternative lines are choices, not consecutive road sections.
            add(line.get('name') or '公交/地铁', 'transit', line.get('polyline'))
        for field, label in (('railway', '铁路'), ('taxi', '出租车')):
            leg = vehicle_leg(segment, field)
            if leg:
                add(leg.get('name') or label, field, leg.get('polyline'))
        if not steps and not lines and not vehicle_leg(segment, 'railway') and not vehicle_leg(segment, 'taxi'):
            if not isinstance(walking, dict) or str(walking.get('distance') or '0') not in ('0', '0.0'):
                add('未返回轨迹的路段', 'unknown')
    return result


def geometry_status(data):
    states = []
    for row in transits(data):
        parts = route_parts(row)
        known = sum(bool(part['path']) for part in parts)
        states.append('available' if parts and known == len(parts) else 'partial' if known else 'unavailable')
    return ('available' if states and all(state == 'available' for state in states)
            else 'partial' if any(state != 'unavailable' for state in states) else 'unavailable')


def geometry_ok(data):
    """Every transit needs a drawable walk/bus path for the distances it reports."""
    return geometry_status(data) == 'available'


def for_tool(result):
    """Keep complete bus/walk polylines instead of the generic tool size cap."""
    compact = {key: result[key] for key in ('tool', 'source', 'queried_at', 'geometry_status',
               'fallback_used', 'warning') if key in result}
    data = result.get('data', {})
    route = data.get('route', data) if isinstance(data, dict) else {}
    if not isinstance(route, dict):
        route = {}
    compact_route = {key: route[key] for key in ('origin', 'destination', 'distance', 'taxi_cost') if key in route}
    compact_route['transits'] = []
    for transit in transits(data):
        row = {key: transit[key] for key in ('distance', 'duration', 'walking_distance', 'cost', 'note') if key in transit}
        row['segments'] = []
        for segment in segments(transit):
            item = {}
            walking = segment.get('walking')
            if isinstance(walking, dict):
                item['walking'] = {key: walking[key] for key in ('origin', 'destination', 'distance', 'duration') if key in walking}
                item['walking']['steps'] = [{key: step[key] for key in ('instruction', 'road', 'distance', 'duration', 'polyline') if key in step}
                                            for step in walk_steps(segment)]
            bus = segment.get('bus')
            if isinstance(bus, dict):
                item['bus'] = {'buslines': [{key: line[key] for key in (
                    'name', 'distance', 'duration', 'polyline', 'via_num',
                    'departure_stop', 'arrival_stop', 'via_stops') if key in line}
                    for line in buslines(segment)]}
            for field in ('railway', 'taxi'):
                leg = vehicle_leg(segment, field)
                if leg:
                    item[field] = leg
            row['segments'].append(item)
        compact_route['transits'].append(row)
    compact['data'] = {'route': compact_route}
    return compact


def web_transit(arguments, base, timeout):
    if set(arguments) - WEB_PARAMETERS:
        raise ValueError('存在无法安全映射的公交参数，未执行 Web 补查')
    params = dict(arguments)
    try:
        for key in ('origin', 'destination'):
            params[key] = ','.join('%.6f' % n for n in coordinate(params[key]))
        city = params.get('city') or params.get('cityd')
        cityd = params.get('cityd') or params.get('city')
        if not city or not cityd:
            raise ValueError('公交查询缺少城市，未执行 Web 补查')
        params['city'], params['cityd'] = city, cityd
        if any(not isinstance(value, (str, int, float, bool)) for value in params.values()):
            raise ValueError()
    except (KeyError, ValueError, TypeError):
        raise ValueError('公交起终点或城市无效，未执行 Web 补查') from None
    params.update(key=web_key(base), extensions='all', output='JSON')
    url = 'https://restapi.amap.com/v3/direction/transit/integrated?' + urllib.parse.urlencode(params)
    # A transport exception can contain the key-bearing URL. Never forward it.
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(url, timeout=timeout) as response:
            raw = response.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError()
        data = json.loads(raw.decode('utf-8'))
    except Exception:
        raise RuntimeError('高德 Web 公交补查暂时不可用') from None
    if not isinstance(data, dict) or str(data.get('status')) != '1':
        raise ValueError('高德 Web 公交补查未返回可用方案')
    if not transits(data):
        raise NoRouteError('高德未返回可用公交方案')
    return {'tool': TOOL, 'source': '高德 Web 服务 API（公交）',
            'queried_at': timestamp(), 'data': data, 'fallback_used': True}


def complete(query_mcp, arguments, base, timeout):
    deadline = time.monotonic() + timeout
    try:
        original = copy.deepcopy(query_mcp(TOOL, arguments, base, timeout=min(timeout, 15)))
        original.setdefault('source', '高德地图 MCP')
        original['geometry_status'] = geometry_status(original.get('data'))
    except (ValueError, RuntimeError, OSError):
        original = {'tool': TOOL, 'source': '高德地图 MCP', 'queried_at': timestamp(),
                    'data': {}, 'geometry_status': 'unavailable'}
    if original['geometry_status'] == 'available':
        return original
    left = deadline - time.monotonic()
    remaining = remaining_tool_seconds()
    if remaining is not None:
        left = min(left, remaining)
    reason = '本轮查询时间已用完'
    if left > 0:
        try:
            replacement = web_transit(arguments, base, min(left, 12))
            replacement['geometry_status'] = geometry_status(replacement['data'])
            if replacement['geometry_status'] in ('available', 'partial'):
                if replacement['geometry_status'] == 'partial':
                    replacement['warning'] = '仅部分公交/公共交通路段有轨迹，缺失路段不连线。'
                return replacement
            reason = 'Web 补查仍缺少完整公交轨迹'
        except NoRouteError:
            if not transits(original.get('data')):
                raise
            reason = 'Web 补查未返回可用公交方案'
        except ValueError as exc:
            # Only local validation emits ValueError; never include provider text.
            reason = str(exc)
        except RuntimeError:
            reason = '高德 Web 公交补查暂时不可用'
    warning = ('仅部分路段有轨迹，补查未能取得完整路线：' if original['geometry_status'] == 'partial'
               else '未取得路线轨迹：') + reason + '。缺失路段不连线。'
    original.update(warning=warning, fallback_used=False)
    for transit in transits(original.get('data')):
        transit['note'] = warning
    if not transits(original.get('data')):
        raise RuntimeError(warning) from None
    return original
