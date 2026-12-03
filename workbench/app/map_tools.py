"""The small-model chat uses the same exhibits as filesystem-enabled skills."""
from . import amap
from .chat_artifacts import ArtifactStore
from reminder_core.mcp_client import limit_result


def tools(base):
    string = {'type': 'string'}
    location = {'type': 'array', 'items': {'type': 'number'}, 'minItems': 2, 'maxItems': 2}
    reference = {'type': 'object', 'properties': {
        'name': string, 'location': location, 'kind': {'type': 'string', 'enum': ['place', 'user']},
        'observed_at': string, 'accuracy_m': {'type': 'number', 'exclusiveMinimum': 0}}, 'required': ['name', 'location']}
    user_location = {'type': 'string', 'enum': ['phone', 'computer']}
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
        'duration_s': {'type': 'number', 'minimum': 0},
        'path_segments': {'type': 'array', 'maxItems': 200, 'items': {'type': 'object', 'properties': {
            'name': string, 'mode': string, 'path': {'type': 'array', 'items': location}}}},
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
        'intent': {'type': 'string', 'enum': ['position', 'travel']},
        'preferred_mode': {'type': 'string', 'enum': ['', 'driving', 'transit', 'walking', 'cycling']},
        'route_notice': string,
        'reference': reference, 'user_location': user_location, 'location_note': string,
        'points': points, 'routes': routes, 'days': days,
        'center': {'type': 'object', 'properties': {'name': string, 'location': location}, 'required': ['location']},
        'radius_m': {'type': 'integer', 'minimum': 1, 'maximum': 50000},
        'weather': {'type': 'object', 'properties': {'title': string, 'summary': string, 'details': info}}},
        'required': ['points', 'intent']}

    def publish(payload):
        return {'artifact': ArtifactStore(base).create(payload)}

    endpoint = {'type': 'object', 'properties': {'name': string, 'location': location, 'poi_id': string, 'city': string}}
    def route_map(args, ctx, key):
        from .route_planner import plan_routes
        return publish(plan_routes(args, base))

    def query_map(args, ctx, key):
        result = amap.query(args['tool'], args['arguments'], base)
        if args['tool'] in ('maps_direction_driving', 'maps_direction_walking'):
            from .driving import for_tool
            return for_tool(result)
        if args['tool'] == 'maps_direction_transit_integrated':
            from .transit import for_tool
            return for_tool(result)
        return limit_result(result)

    return [
        ('amap_route_map',
         '优先用此入口展示从当前位置或指定起点到目标的路线：一次查询驾车、公交及适合距离的步行，按预计用时排序并默认显示第一项。用户说看公交/步行/驾车时设置 preferred_mode，仅调整优先顺序，其他可用方式保留。指定方式无方案或查询失败会说明并展示其他方式。目的地使用已确认 location 或 poi_id，可带 city；起点省略时先读手机定位，手机不可用改用电脑位置，两者都不可用会说明并请用户给起点或刷新定位；用户明确指定起点时以用户为准。明确只用电脑才传 user_location=computer；两地 city 分别指定，不猜城市。部分公交轨迹分段保留，不跨缺口连线。walking_limit_m 默认3000，优先步行时允许展示长步行。成功后附 artifact.markdown。',
         {'destination': endpoint, 'origin': endpoint, 'user_location': user_location,
          'preferred_mode': {'type': 'string', 'enum': ['', 'driving', 'transit', 'walking']},
          'modes': {'type': 'array', 'items': {'type': 'string', 'enum': ['driving', 'transit', 'walking']}, 'minItems': 1, 'maxItems': 3},
          'walking_limit_m': {'type': 'number', 'minimum': 0}, 'city': string, 'cityd': string,
          'date': string, 'time': string, 'title': string}, ['destination'], route_map),
        ('amap_search_map',
         '明确只看位置、分布与直线距离时使用；默认从我到目标的出行比较优先用 amap_route_map。scene=place 地点详情，explore 周边/多点。已确认地点用 poi_id。location/center_name/radius 仅控制周边搜索范围；reference 是独立距离参照，不改变搜索范围。离我多远、附近等以我为参照的问题用 user_location=phone：手机优先，手机不可用改用电脑位置；两者都不可用时说明并请用户给地点或刷新定位，不猜位置。明确只用电脑时传 computer。user_location 与 reference 二选一。成功后附 artifact.markdown。',
         {'keywords': string, 'poi_id': string, 'city': string, 'location': location, 'center_name': string,
          'scene': {'type': 'string', 'enum': ['auto', 'place', 'explore']},
          'user_location': user_location, 'reference': reference,
          'radius': {'type': 'integer', 'minimum': 1, 'maximum': 50000},
          'limit': {'type': 'integer', 'minimum': 1, 'maximum': 8}, 'title': string, 'summary': string},
         [], lambda args, ctx, key: publish(amap.search_map(args, base))),
        ('amap_query', '高德只读查询：地点、地理编码、天气、路径。tool 填实际 MCP 工具名，arguments 填对应参数。驾车、步行和公交查询会整理完整分段轨迹，缺失时自动用高德 Web 接口补查一次；公交须传 city 和 cityd。结果含 source、geometry_status，失败含 warning。补查成功后路径、距离、用时采用同一个 Web 方案，不能与旧结果混用。默认出行比较优先用 amap_route_map，一次查询多种方式并排序；此工具用于自定义查询。搜索并展示地点时优先 amap_search_map。',
         {'tool': {'type': 'string', 'enum': sorted(amap.READ_TOOLS)},
          'arguments': {'type': 'object'}}, ['tool', 'arguments'],
         query_map),
        ('create_map_view', '地图 intent 必填：只看位置/分布/远近用 position，隐藏交通信息；关心怎么去、公交/驾车多久才用 travel。驾车先用 amap_query 查询，采用所选方案的完整 path、距离与预计用时；缺轨迹的方案会标注降级，不用直线冒充道路。路线用 origin_id/destination_id 引用 points 中的显式起终点。travel 有有效 reference/user_location 且漏传起点时后台在关系明确时补齐；多目的地须明确 destination_id。reference 用于直线距离，以我为参照用 user_location=phone（手机优先、手机不可用改用电脑位置，两者都不可用时说明并请用户指定），电脑须明确指定 computer，两者二选一。scene=place/explore/route/itinerary，行程用 days.stops。成功后附 artifact.markdown。',
         {'title': string, 'summary': string, 'map': map_schema}, ['title', 'map'],
         lambda args, ctx, key: publish(dict(args, kind='map'))),
        ('create_html_view', '保存自包含 HTML 页面供聊天内交互展示，在交互图表、筛选列表或对比卡片比纯文字清晰时可主动使用。CSS/JS 内联；不访问工作台 API，不包含密钥。地图优先使用专用工具。成功后展示 artifact.markdown。',
         {'title': string, 'summary': string, 'html': string}, ['title', 'html'],
         lambda args, ctx, key: publish(dict(args, kind='html'))),
    ]
