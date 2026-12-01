"""Complete driving geometry without combining different route plans."""
import copy
import json
import math
import time
import urllib.parse
import urllib.request

from core.application.chat import remaining_tool_seconds
from .location_conversion import web_key
from .map_schema import coordinate, relative_position, timestamp
from .route_policy import NoRouteError

MAX_BYTES = 8 * 1024 * 1024
WEB_PARAMETERS = frozenset(('origin', 'destination', 'originid', 'destinationid',
    'strategy', 'waypoints', 'avoidpolygons', 'province', 'number',
    'cartype', 'ferry', 'roadaggregation', 'nosteps', 'extensions', 'output'))


def path_points(value):
    if isinstance(value, str):
        value = value.split(';') if value.strip() else []
    if not isinstance(value, list) or not 2 <= len(value) <= 20000:
        raise ValueError('没有完整轨迹')
    result = []
    for raw in value:
        point = coordinate(raw)
        if not result or point != result[-1]:
            result.append(point)
    if len(result) < 2:
        raise ValueError('没有完整轨迹')
    return result


def geometry(plan):
    """Prefer a complete path; otherwise require geometry for every step."""
    for key in ('path', 'polyline'):
        try:
            return path_points(plan.get(key))
        except ValueError:
            pass
    steps = plan.get('steps')
    if not isinstance(steps, list) or not steps:
        return []
    result = []
    try:
        route_distance = float(plan.get('distance'))
        if not math.isfinite(route_distance) or route_distance < 0:
            route_distance = math.inf
    except (TypeError, ValueError):
        route_distance = math.inf
    try:
        for step in steps:
            if not isinstance(step, dict):
                return []
            points = path_points(step.get('polyline') or step.get('path'))
            # Amap steps can leave small junction gaps; concatenate them in
            # provider order. A jump longer than the entire plan is inconsistent.
            if result and relative_position(result[-1], points[0])[0] > route_distance + 1:
                return []
            result.extend(points[1:] if result and result[-1] == points[0] else points)
        return result if len(result) <= 20000 else []
    except ValueError:
        return []


def plans(data):
    if not isinstance(data, dict):
        return []
    route = data.get('route', data)
    if not isinstance(route, dict):
        return []
    rows = route.get('paths')
    if isinstance(rows, dict):
        rows = [rows]
    # Some MCP responses flatten a single route rather than returning paths.
    if rows is None and any(key in route for key in ('path', 'steps', 'polyline')):
        rows = [route]
    return rows if isinstance(rows, list) and all(isinstance(row, dict) for row in rows) else []


def normalize(result):
    result = copy.deepcopy(result)
    rows = plans(result.get('data'))
    for plan in rows:
        plan['path'] = geometry(plan)
    result['geometry_status'] = 'available' if rows and all(plan['path'] for plan in rows) else 'unavailable'
    return result


def for_tool(result):
    """Drop duplicate provider geometry, preserving the entire drawable path.

    The generic tool limiter caps every list at 200 entries, which would
    silently cut off a longer road. Driving results must not use that limiter.
    CLI --output still retains the complete provider response.
    """
    compact = {key: result[key] for key in ('tool', 'source', 'queried_at', 'geometry_status',
               'fallback_used', 'warning') if key in result}
    data = result.get('data', {})
    route = data.get('route', data)
    compact_route = {key: route[key] for key in ('origin', 'destination', 'taxi_cost') if key in route}
    compact_route['paths'] = []
    for plan in plans(data):
        item = {key: plan[key] for key in ('distance', 'duration', 'path', 'note', 'strategy',
                'tolls', 'toll_distance', 'traffic_lights', 'restriction') if key in plan}
        item['steps'] = [{key: step[key] for key in ('instruction', 'road', 'distance', 'duration',
                'orientation', 'action', 'assistant_action') if key in step}
                for step in plan.get('steps', []) if isinstance(step, dict)] if isinstance(plan.get('steps'), list) else []
        compact_route['paths'].append(item)
    compact['data'] = {'route': compact_route}
    return compact


def web_driving(arguments, base, timeout):
    return web_route(arguments, base, timeout, 'driving')


def web_walking(arguments, base, timeout):
    return web_route(arguments, base, timeout, 'walking')


def web_route(arguments, base, timeout, kind):
    label = '驾车' if kind == 'driving' else '步行'
    allowed = WEB_PARAMETERS if kind == 'driving' else {'origin', 'destination'}
    if set(arguments) - allowed:
        raise ValueError('存在无法安全映射的%s参数，未执行 Web 补查' % label)
    params = dict(arguments)
    try:
        for key in ('origin', 'destination'):
            # Preserve the API's heading-aware origin points when present.
            raw = params[key]
            locations = raw.split('|') if kind == 'driving' and key == 'origin' and isinstance(raw, str) else [raw]
            if not 1 <= len(locations) <= (3 if key == 'origin' else 1):
                raise ValueError()
            params[key] = '|'.join(','.join('%.6f' % n for n in coordinate(point)) for point in locations)
        if any(not isinstance(value, (str, int, float, bool)) for value in params.values()):
            raise ValueError()
    except (KeyError, ValueError, TypeError):
        raise ValueError('%s起终点或参数无效，未执行 Web 补查' % label) from None
    params.update(key=web_key(base), output='JSON')
    if kind == 'driving':
        params.update(extensions='all', nosteps='0', roadaggregation='false')
    url = 'https://restapi.amap.com/v3/direction/' + kind + '?' + urllib.parse.urlencode(params)
    # A transport exception can contain the key-bearing URL. Never forward it.
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(url, timeout=timeout) as response:
            raw = response.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError()
        data = json.loads(raw.decode('utf-8'))
    except Exception:
        raise RuntimeError('高德 Web %s补查暂时不可用' % label) from None
    if not isinstance(data, dict) or str(data.get('status')) != '1':
        raise ValueError('高德 Web %s补查未返回可用方案' % label)
    if not plans(data):
        raise NoRouteError('高德未返回可用%s方案' % label)
    return {'tool': 'maps_direction_' + kind, 'source': '高德 Web 服务 API（%s）' % label,
            'queried_at': timestamp(), 'data': data, 'fallback_used': True}


def complete(query_mcp, arguments, base, timeout, kind='driving'):
    tool = 'maps_direction_' + kind
    label = '驾车' if kind == 'driving' else '步行'
    deadline = time.monotonic() + timeout
    try:
        original = normalize(query_mcp(tool, arguments, base, timeout=min(timeout, 15)))
        original.setdefault('source', '高德地图 MCP')
    except (ValueError, RuntimeError, OSError):
        original = {'tool': tool, 'source': '高德地图 MCP',
                    'queried_at': timestamp(), 'data': {}, 'geometry_status': 'unavailable'}
    if original['geometry_status'] == 'available':
        return original
    left = deadline - time.monotonic()
    remaining = remaining_tool_seconds()
    if remaining is not None:
        left = min(left, remaining)
    reason = '本轮查询时间已用完'
    if left > 0:
        try:
            replacement = normalize((web_driving if kind == 'driving' else web_walking)(arguments, base, min(left, 12)))
            if replacement['geometry_status'] == 'available':
                return replacement
            reason = 'Web 补查仍缺少完整道路轨迹'
        except NoRouteError:
            if not plans(original.get('data')):
                raise
            reason = 'Web 补查未返回可用%s方案' % label
        except ValueError as exc:
            # Only local validation emits ValueError; never include provider text.
            reason = str(exc)
        except RuntimeError:
            reason = '高德 Web %s补查暂时不可用' % label
    warning = '未取得路线轨迹：' + reason + '。仅可展示已确认地点和可靠的查询数据。'
    original.update(warning=warning, fallback_used=False)
    for plan in plans(original.get('data')):
        if not plan['path']:
            plan['note'] = warning
    if not plans(original.get('data')):
        raise RuntimeError(warning) from None
    return original
