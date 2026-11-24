"""The small-model chat uses the same exhibits as filesystem-enabled skills."""
from . import amap
from .chat_artifacts import ArtifactStore
from reminder_core.mcp_client import limit_result


def tools(base):
    string = {'type': 'string'}
    location = {'type': 'array', 'items': {'type': 'number'}, 'minItems': 2, 'maxItems': 2}
    info = {'type': 'array', 'maxItems': 20, 'items': {'type': 'object',
        'properties': {'label': string, 'value': string}, 'required': ['label', 'value']}}
    points = {'type': 'array', 'minItems': 1, 'maxItems': 100, 'items': {
        'type': 'object', 'properties': {**{key: string for key in (
            'name', 'id', 'address', 'category', 'note', 'group', 'role', 'rating', 'cost',
            'opening_hours', 'phone', 'business_area', 'city', 'distance', 'distance_kind', 'travel_time')},
            'role': {'type': 'string', 'enum': ['', 'origin', 'destination', 'center', 'stop']},
            'location': location, 'distance_m': {'type': 'number', 'minimum': 0},
            'photos': {'type': 'array', 'maxItems': 6, 'items': string}, 'details': info},
        'required': ['name', 'location']}}
    routes = {'type': 'array', 'maxItems': 12, 'items': {
        'type': 'object', 'properties': {**{key: string for key in (
            'id', 'name', 'distance', 'duration', 'mode', 'note', 'fare', 'walking_distance',
            'origin_id', 'destination_id', 'group')},
        'path': {'type': 'array', 'items': location}, 'steps': {'type': 'array', 'maxItems': 60,
        'items': {'type': 'object', 'properties': {key: string for key in (
            'mode', 'instruction', 'line', 'from', 'to', 'distance', 'duration')}}}}}}
    days = {'type': 'array', 'maxItems': 30, 'items': {'type': 'object', 'properties': {
        **{key: string for key in ('id', 'label', 'date', 'summary', 'duration', 'distance', 'cost')},
        'stops': {'type': 'array', 'items': {'type': 'object', 'properties': {
            key: string for key in ('point_id', 'time', 'duration', 'note')}, 'required': ['point_id']}}},
        'required': ['stops']}}
    map_schema = {'type': 'object', 'properties': {
        **{key: string for key in ('city', 'source', 'queried_at', 'focus_id')},
        'scene': {'type': 'string', 'enum': ['auto', 'place', 'explore', 'route', 'itinerary']},
        'points': points, 'routes': routes, 'days': days,
        'center': {'type': 'object', 'properties': {'name': string, 'location': location}, 'required': ['location']},
        'radius_m': {'type': 'integer', 'minimum': 1, 'maximum': 50000},
        'weather': {'type': 'object', 'properties': {'title': string, 'summary': string, 'details': info}}},
        'required': ['points']}

    def publish(payload):
        return {'artifact': ArtifactStore(base).create(payload)}

    return [
        ('amap_search_map',
         '当地点关系、周边候选或单点信息用地图更清楚时，可主动搜索并展示，无需用户说“画地图”。scene=place 单点详情，explore 周边/多点，auto 自动选择。已确认地点用 poi_id，周边用 location、center_name、radius。成功后附 artifact.markdown。',
         {'keywords': string, 'poi_id': string, 'city': string, 'location': location, 'center_name': string,
          'scene': {'type': 'string', 'enum': ['auto', 'place', 'explore']},
          'radius': {'type': 'integer', 'minimum': 1, 'maximum': 50000},
          'limit': {'type': 'integer', 'minimum': 1, 'maximum': 8}, 'title': string, 'summary': string},
         [], lambda args, ctx, key: publish(amap.search_map(args, base))),
        ('amap_query', '高德只读查询：地点、地理编码、天气、路径。tool 填实际 MCP 工具名，arguments 填对应参数。搜索并展示地点时优先 amap_search_map。',
         {'tool': {'type': 'string', 'enum': sorted(amap.READ_TOOLS)},
          'arguments': {'type': 'object'}}, ['tool', 'arguments'],
         lambda args, ctx, key: limit_result(amap.query(args['tool'], args['arguments'], base))),
        ('create_map_view', '在空间分布、出行对比或行程安排用地图更清楚时主动展示。scene 自动或指定 place 详情/explore 周边/route 通勤/itinerary 行程；保留评分、营业时间、照片、费用等可用字段。路线通过 origin_id/destination_id 关联地点，多日行程用 days.stops；没有真实路径就省略 path。成功后附 artifact.markdown。',
         {'title': string, 'summary': string, 'map': map_schema}, ['title', 'map'],
         lambda args, ctx, key: publish(dict(args, kind='map'))),
        ('create_html_view', '保存自包含 HTML 页面供聊天内交互展示，在交互图表、筛选列表或对比卡片比纯文字清晰时可主动使用。CSS/JS 内联；不访问工作台 API，不包含密钥。地图优先使用专用工具。成功后展示 artifact.markdown。',
         {'title': string, 'summary': string, 'html': string}, ['title', 'html'],
         lambda args, ctx, key: publish(dict(args, kind='html'))),
    ]
