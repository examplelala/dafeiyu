"""Isolated browser fixture; never starts workers or opens the production DB."""
import argparse
import datetime as dt
import json
from pathlib import Path
import shutil
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from serve import Console
from app.chat_artifacts import ArtifactStore
from app.amap import search_map
from app.agent_cards import normalize_message
from app.route_planner import plan_routes
from test_route_planner import providers, ORIGIN, DESTINATION

parser = argparse.ArgumentParser()
parser.add_argument('--base', type=Path, required=True)
parser.add_argument('--live', action='store_true')
args = parser.parse_args()
args.base.mkdir(parents=True, exist_ok=True)
store = ArtifactStore(args.base)
if args.live:
    source = Path(__file__).resolve().parents[1]
    shutil.copyfile(source / 'map-config.json', args.base / 'map-config.json')
    item = search_map({'keywords': '西湖博物馆', 'city': '杭州', 'limit': 3,
                       'title': '西湖畔 · 博物馆漫游'}, args.base)
else:
    item = {'kind': 'map', 'title': '西湖畔 · 博物馆漫游', 'summary': '用于验证页面布局和交互的模拟数据。',
            'map': {'city': '杭州', 'source': '独立测试数据', 'points': [
                {'name': '博物馆一', 'location': [120.148, 30.236], 'address': '测试地址一', 'group': '第一天'},
                {'name': '博物馆二', 'location': [120.14, 30.25], 'address': '测试地址二', 'group': '第二天'},
                {'name': '<img src=x onerror=alert(1)>', 'location': [120.15, 30.24], 'address': '安全测试地点'}]}}
receipt = store.create(item)
chart = store.create({'kind': 'chart', 'title': '完成数量', 'chart': {
    'type': 'bar', 'title': '完成数量', 'unit': '项', 'data_status': 'example',
    'labels': ['九月', '十月', '十一月'], 'series': [{'name': '数量', 'values': [12, 0, None]}],
    'sources': [{'label': '独立测试数据'}]}})
diagram = store.create({'kind': 'diagram', 'title': '处理流程', 'diagram': 'flowchart LR\n A[查询] --> B[展示] --> C[分析]'})
long_diagram = store.create({'kind': 'diagram', 'title': '长流程缩放测试', 'diagram': 'flowchart TD\n' + '\n'.join(
    'N%d[测试步骤%d] --> N%d[测试步骤%d]' % (i, i, i+1, i+1) for i in range(20))})
linked_card = normalize_message({'message_id': 'linked-chart-card', 'msg_type': 'interactive',
    'sender': {'sender_type': 'app'}, 'body': {'content': json.dumps({'json_card': json.dumps({
        'body': {'property': {'elements': [{'tag': 'markdown', 'property': {'elements': [
            {'tag': 'plain_text', 'property': {'content': '统计如下：'}}, {'tag': 'br'},
            {'tag': 'link', 'property': {'content': '完成数量', 'url': {'url': 'https://work.example.test'+chart['path']}}},
            {'tag': 'br'}, {'tag': 'plain_text', 'property': {'content': '以上为独立测试数据。'}}]}}]}}})})}})
comparison = {**item, 'title': '多种出行方式 · 对比展示', 'summary': '用户提供的出行数据用于页面验证，地图地点为独立测试数据。',
              'map': {**item['map'], 'intent': 'travel', 'source': '页面验证数据', 'routes': [
                  {'name': '驾车', 'mode': 'driving', 'distance': '3.3 km', 'duration': '约 9–10 分钟',
                   'note': '不含实时拥堵', 'path': [point['location'] for point in item['map']['points'][:2]]},
                  {'name': '公交', 'mode': 'transit', 'distance': '3.36 km', 'duration': '约 34 分钟',
                   'note': '步行 1.1 km → 301路（西校门站 → 地铁红高路站）→ 步行 278 m',
                   'steps': [{'mode': '步行', 'distance': '1.1 km'},
                             {'mode': '公交', 'line': '301路', 'from': '西校门站', 'to': '地铁红高路站'},
                             {'mode': '步行', 'distance': '278 m'}]},
                  {'name': '骑行', 'mode': 'cycling', 'distance': '3.32 km', 'duration': '约 13 分钟'},
                  {'name': '步行', 'mode': 'walking', 'distance': '3.24 km', 'duration': '约 43 分钟'},
                  {'name': '直线', 'mode': 'straight', 'distance': '2.59 km', 'note': '参考值'},
              ]}}
comparison_receipt = store.create(comparison)
scene_points = [{**p, 'id': 'scene-%d' % (i+1), 'rating': ['3.9', '4.8', '4.3'][i],
                 'distance_m': [900, 200, 600][i], 'distance': ['900 m', '200 m', '600 m'][i],
                 'distance_kind': 'straight', 'cost': ['人均 30 元', '人均 20 元', '免费'][i]}
                for i, p in enumerate(item['map']['points'])]
single = store.create({'kind': 'map', 'title': '单地点详情', 'map': {'scene': 'place', 'points': [
    {**scene_points[0], 'opening_hours': '09:00–18:00', 'phone': '测试电话',
     'photos': ['https://store.is.autonavi.com/showpic/fixture.jpg'],
     'details': [{'label': '停车', 'value': '已提供的停车信息'}]}],
    'weather': {'title': '天气信息', 'summary': '模拟数据', 'details': [{'label': '风力', 'value': '模拟值'}]}}})
explore = store.create({'kind': 'map', 'title': '周边探索', 'map': {'scene': 'explore', 'points': scene_points,
    'center': {'name': '已知中心', 'location': scene_points[0]['location']}, 'radius_m': 1500}})
multi = store.create({'kind': 'map', 'title': '多目的地通勤', 'map': {'intent': 'travel', 'scene': 'route', 'points': scene_points, 'routes': [
    {'name': '驾车', 'origin_id': 'scene-1', 'destination_id': 'scene-2', 'duration': '20 分钟'},
    {'name': '公交', 'origin_id': 'scene-1', 'destination_id': 'scene-2', 'duration': '40 分钟'},
    {'name': '步行', 'origin_id': 'scene-1', 'destination_id': 'scene-3', 'duration': '30 分钟'}]}})
itinerary = store.create({'kind': 'map', 'title': '两日行程', 'map': {'intent': 'travel', 'scene': 'itinerary', 'points': scene_points,
    'days': [{'id': 'one', 'label': '第一天', 'stops': [{'point_id': 'scene-1', 'time': '09:00'}, {'point_id': 'scene-2', 'time': '下午'}]},
             {'id': 'two', 'label': '第二天', 'stops': [{'point_id': 'scene-3', 'time': '上午'}]}],
    'routes': [{'name': '步行', 'origin_id': 'scene-1', 'destination_id': 'scene-2', 'group': 'one', 'duration': '15 分钟',
                'path': [point['location'] for point in scene_points[:2]]}]}})
reference = {'name': '我的位置（模拟定位）', 'kind': 'user', 'location': [120.13, 30.22],
             'accuracy_m': 30, 'observed_at': dt.datetime.now(dt.timezone.utc).isoformat()}
positions = {}
for name, points, ref in [('single', scene_points[:1], reference), ('multiple', scene_points, reference),
                          ('pair', scene_points[1:2], {'name': '测试参照点 A', 'kind': 'place', 'location': scene_points[0]['location']}),
                          ('far', [{'name': '异地测试目标', 'location': [116.4, 39.9]}], reference)]:
    positions[name] = store.create({'kind': 'map', 'title': '位置关系 · ' + name,
        'summary': '用于验证交互的模拟地点与定位，不代表用户实际位置。',
        'map': {'intent': 'position', 'scene': 'place' if len(points) == 1 else 'explore',
                'source': '独立模拟测试数据', 'points': points, 'reference': ref,
                'routes': [{'name': '不应展示的公交', 'duration': '模拟用时'}]}})
positions['unavailable'] = store.create({'kind': 'map', 'title': '定位不可用',
    'summary': '独立测试数据，未启用定位。', 'map': {'intent': 'position', 'user_location': 'phone', 'points': scene_points[:1]}})
driving_reference = {}
for name, path in [('complete', [[120.13, 30.22], [120.14, 30.23], scene_points[0]['location']]), ('unavailable', '')]:
    driving_reference[name] = store.create({'kind': 'map', 'title': '驾车起点补齐 · 测试',
        'summary': '用于验证标记与轨迹的模拟数据，不代表真实道路或用户位置。',
        'map': {'intent': 'travel', 'scene': 'route', 'source': '独立模拟测试数据',
                'reference': {'name': '模拟起点', 'location': [120.13, 30.22]},
                'points': [scene_points[0]], 'routes': [{'name': '驾车', 'mode': 'driving',
                    'distance': '模拟距离', 'duration': '模拟用时', 'path': path}]}})
route_comparisons = {}
for key, preferred, options in [('fastest', '', {}), ('prefer_bus', 'transit', {}),
                                ('bus_missing', 'transit', {'transit_failure': True}),
                                ('partial', 'transit', {'partial': True})]:
    with patch('app.amap.query', side_effect=providers(**options)):
        sample = plan_routes({'origin': ORIGIN, 'destination': DESTINATION, 'preferred_mode': preferred}, args.base)
    sample.update(title='路线排序与切换 · 模拟测试', summary='独立模拟路线与用时，用于验证排序、优先方式与部分轨迹。')
    route_comparisons[key] = store.create(sample)
server = Console(('127.0.0.1', 0), db=args.base / 'isolated.sqlite3', remote_password='fixture-password')
html = store.create({'kind': 'html', 'title': '交互图表隔离测试', 'html': '''<!doctype html><html><body>
<button id="counter">点击 0</button><p id="isolation"></p><script>
let n=0;document.getElementById('counter').onclick=()=>document.getElementById('counter').textContent='点击 '+(++n);
let blocked=false;try{parent.document.body; }catch{blocked=true;}
document.getElementById('isolation').textContent=blocked?'isolated':'unsafe';
</script></body></html>'''})
print(json.dumps({'port': server.server_port, 'map': receipt, 'chart': chart, 'diagram': diagram, 'long_diagram': long_diagram, 'linked_card': linked_card, 'comparison': comparison_receipt, 'html': html,
                  'positions': positions, 'driving_reference': driving_reference,
                  'route_comparisons': route_comparisons,
                  'scenes': {'place': single, 'explore': explore, 'route': multi, 'itinerary': itinerary}}), flush=True)
try:
    server.serve_forever()
finally:
    server.server_close()
