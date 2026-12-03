"""Durability, coordinate validation, API isolation and real chat tool receipts."""
import datetime as dt
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.chat_artifacts import ArtifactStore, CONTENT_CSP, validate_map
from app import amap, routes
from core.application.chat import ChatFlow
from core.contracts import InvocationContext


def payload():
    return {'kind': 'map', 'title': '地点 <测试>', 'summary': '独立测试数据',
            'map': {'points': [{'name': '<img src=x onerror=alert(1)>', 'location': [120.1, 30.2]}]}}


class ExhibitTests(unittest.TestCase):
    def test_persists_and_generates_safe_map_html(self):
        with tempfile.TemporaryDirectory() as folder:
            store = ArtifactStore(folder)
            result = store.create(payload())
            reopened = ArtifactStore(folder).read(result['id'])
            self.assertEqual(reopened['map']['points'][0]['location'], [120.1, 30.2])
            content = store.content(reopened)
            self.assertIn('\\u003cimg', content)
            self.assertNotIn('<img src=x', content)
            self.assertNotIn('{{DATA}}', content)
            self.assertIn('/artifacts/' + result['id'], result['markdown'])
            self.assertNotIn('map', store.receipt(reopened))

    def test_rejects_invalid_coordinates_routes_and_traversal(self):
        for value in ([181, 30], [120, -91], [float('nan'), 30], [True, 30], '120,no'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_map({'points': [{'location': value}]})
        with self.assertRaises(ValueError):
            validate_map({'points': [{'location': [120, 30]}], 'routes': [{'path': [[120, 30]]}]})
        with tempfile.TemporaryDirectory() as folder:
            store = ArtifactStore(folder)
            self.assertIsNone(store.read('../map-config'))
            self.assertIsNone(store.read('A' * 32))

    def test_credentials_are_not_stored_in_exhibit_or_metadata(self):
        with tempfile.TemporaryDirectory() as folder:
            store = ArtifactStore(folder)
            Path(folder, 'map-config.json').write_text(json.dumps({'js_key': 'private-test-key'}))
            receipt = store.create(payload())
            self.assertNotIn('private-test-key', json.dumps(receipt))
            self.assertNotIn('private-test-key', (store.root / (receipt['id'] + '.json')).read_text())
            self.assertIn('private-test-key', store.content(store.read(receipt['id'])))

    def test_scene_inference_and_historic_pair_are_unambiguous(self):
        single = validate_map(payload()['map'])
        self.assertEqual(single['scene'], 'place')
        points = [{'id': 'a', 'location': [120, 30], 'role': '起点'}, {'id': 'b', 'location': [121, 31], 'role': '终点'}]
        self.assertEqual(validate_map({'points': points})['scene'], 'explore')
        pair = validate_map({'points': points, 'routes': [{'name': '步行'}]})
        self.assertEqual(pair['scene'], 'route')
        self.assertEqual([p['role'] for p in pair['points']], ['origin', 'destination'])
        self.assertEqual((pair['routes'][0]['origin_id'], pair['routes'][0]['destination_id']), ('a', 'b'))
        multiple = validate_map({'points': points + [{'id': 'c', 'location': [122, 32]}], 'routes': [{}]})
        self.assertEqual(multiple['routes'][0]['destination_id'], '')

    def test_rich_point_and_weather_survive_publication(self):
        data = payload()
        data['map'].update(scene='place', weather={'title': '天气', 'summary': '查询结果', 'details': [{'label': '更新时间', 'value': '查询时刻'}]})
        data['map']['points'][0].update(rating='4.6', cost='人均 30 元', opening_hours='09:00–18:00',
            photos=['http://store.is.autonavi.com/showpic/example'], details=[{'label': '停车', 'value': '查询结果'}])
        normalized = validate_map(data['map'])
        point = normalized['points'][0]
        self.assertEqual(point['rating'], '4.6')
        self.assertEqual(point['opening_hours'], '09:00–18:00')
        self.assertTrue(point['photos'][0].startswith('https://'))
        self.assertEqual(point['details'][0]['label'], '停车')
        self.assertEqual(normalized['weather']['details'][0]['value'], '查询时刻')
        for url in ['javascript:alert(1)', 'https://autonavi.com.evil.test/pic', 'https://user:pass@amap.com/pic']:
            with self.subTest(url=url), self.assertRaises(ValueError):
                validate_map({'points': [{'location': [120, 30], 'photos': [url]}]})

    def test_itinerary_order_references_and_unknown_destinations(self):
        data = {'points': [{'id': 'a', 'location': [120, 30]}, {'id': 'b', 'location': [121, 31]}],
                'days': [{'id': 'day1', 'stops': [{'point_id': 'b'}, {'point_id': 'a'}]},
                         {'id': 'day2', 'stops': [{'point_id': 'a'}]}],
                'routes': [{'origin_id': 'b', 'destination_id': 'a', 'group': 'day1'}]}
        normalized = validate_map(data)
        self.assertEqual(normalized['scene'], 'itinerary')
        self.assertEqual([s['point_id'] for s in normalized['days'][0]['stops']], ['b', 'a'])
        for invalid in (
            {'points': data['points'], 'routes': [{'destination_id': 'unknown'}]},
            {'points': data['points'], 'days': [{'stops': [{'point_id': 'unknown'}]}]},
            {'points': data['points'], 'scene': 'itinerary'},
            {'points': [data['points'][0], data['points'][0]]},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                validate_map(invalid)

    def test_amap_details_preserve_displayable_fields(self):
        point = amap.points_from_result({'location': '120,30', 'name': '地点', 'rating': '4.8',
            'cost': '25', 'open_time': '10:00–20:00', 'photo': 'http://store.is.autonavi.com/showpic/test'})[0]
        self.assertEqual(point['rating'], '4.8')
        self.assertEqual(point['cost'], '25')
        self.assertEqual(point['opening_hours'], '10:00–20:00')
        self.assertEqual(len(point['photos']), 1)

    def test_nearby_search_preserves_center_and_labels_straight_distance(self):
        result = {'queried_at': '2026-11-18T10:00:00Z', 'data': {'pois': [
            {'id': 'a', 'name': '候选', 'location': '120.01,30', 'rating': '4.2'}]}}
        with patch('app.amap.query', return_value=result):
            item = amap.search_map({'keywords': '餐厅', 'location': [120, 30], 'center_name': '中心', 'radius': 1500})
        normalized = validate_map(item['map'])
        self.assertEqual(normalized['scene'], 'explore')
        self.assertEqual(normalized['center']['name'], '中心')
        self.assertEqual(normalized['radius_m'], 1500)
        self.assertEqual(normalized['points'][0]['distance_kind'], 'straight')
        self.assertGreater(normalized['points'][0]['distance_m'], 900)

    def test_transport_comparison_preserves_details_without_geometry(self):
        data = payload()
        data['map']['intent'] = 'travel'
        data['map']['routes'] = [
            {'name': '驾车', 'mode': 'driving', 'distance': '3.3 km', 'duration': '约 9–10 分钟', 'note': '不含实时拥堵'},
            {'name': '公交', 'mode': 'transit', 'distance': '3.36 km', 'duration': '约 34 分钟',
             'fare': '2 元', 'walking_distance': '1.378 km', 'steps': [
                 {'mode': '步行', 'distance': '1.1 km'},
                 {'line': '301路', 'from': '西校门站', 'to': '地铁红高路站'},
                 {'mode': '步行', 'distance': '278 m'}]},
            {'name': '直线', 'mode': 'straight', 'distance': '2.59 km', 'note': '参考值'},
        ]
        with tempfile.TemporaryDirectory() as folder:
            store = ArtifactStore(folder)
            receipt = store.create(data)
            routes = store.read(receipt['id'])['map']['routes']
        self.assertEqual(routes[0]['path'], [])
        self.assertEqual(routes[1]['steps'][1]['line'], '301路')
        self.assertEqual(routes[1]['steps'][1]['from'], '西校门站')
        self.assertEqual(routes[1]['walking_distance'], '1.378 km')
        self.assertEqual(routes[2]['mode'], 'straight')

    def test_new_position_map_removes_transport_even_when_route_scene_is_supplied(self):
        data = payload()
        data['map'].update(scene='route', routes=[{'name': '公交', 'duration': '测试用时'}])
        data['map']['points'][0].update(travel_time='测试用时', distance='测试路线距离', distance_m=123)
        with tempfile.TemporaryDirectory() as folder:
            store = ArtifactStore(folder)
            normalized = store.read(store.create(data)['id'])['map']
        self.assertEqual(normalized['intent'], 'position')
        self.assertEqual(normalized['scene'], 'place')
        self.assertEqual(normalized['routes'], [])
        self.assertEqual(normalized['points'][0]['travel_time'], '')
        self.assertEqual(normalized['points'][0]['distance'], '')
        self.assertNotIn('distance_m', normalized['points'][0])

    def test_reference_computes_distance_and_direction_without_transport_queries(self):
        data = {'intent': 'position', 'scene': 'place',
                'reference': {'name': '测试参照点', 'kind': 'place', 'location': [120, 30]},
                'points': [{'name': '北边', 'location': [120, 30.01]},
                           {'name': '东边', 'location': [120.01, 30]},
                           {'name': '同一位置', 'location': [120, 30]}]}
        normalized = validate_map(data)
        self.assertEqual(normalized['scene'], 'place')
        self.assertEqual(normalized['points'][0]['direction'], '北')
        self.assertAlmostEqual(normalized['points'][0]['distance_m'], 1112, delta=2)
        self.assertEqual(normalized['points'][1]['direction'], '东')
        self.assertEqual(normalized['points'][2]['distance_m'], 0)
        self.assertEqual(normalized['points'][2]['direction'], '')
        self.assertEqual(normalized['points'][0]['distance_kind'], 'straight')
        self.assertEqual(normalized['points'][0]['distance_reference'], '测试参照点')
        self.assertEqual(validate_map(normalized), normalized)
        for reference in ({'location': [181, 30]}, {'location': [120, 30], 'accuracy_m': float('nan')},
                          {'location': [120, 30], 'observed_at': '2026-11-27T12:00:00'}):
            with self.subTest(reference=reference), self.assertRaises(ValueError):
                validate_map({**data, 'reference': reference})

    def test_distance_reference_does_not_turn_target_search_into_nearby_search(self):
        response = {'queried_at': '2026-11-27T10:00:00Z',
                    'data': {'pois': [{'id': 'a', 'name': '测试目标', 'location': '121,31'}]}}
        reference = {'name': '测试参照点', 'location': [120, 30]}
        with patch('app.amap.query', return_value=response) as query:
            item = amap.search_map({'keywords': '测试目标', 'city': '上海', 'reference': reference})
        query.assert_called_once_with('maps_text_search', {'keywords': '测试目标', 'city': '上海'}, amap.BASE)
        self.assertEqual(item['map']['reference'], reference)
        self.assertNotIn('center', item['map'])
        self.assertNotIn('radius_m', item['map'])
        self.assertEqual(validate_map(item['map'])['points'][0]['distance_kind'], 'straight')

    def test_device_reference_is_snapshotted_and_phone_falls_back_to_computer(self):
        from store import Store
        from core.location import LocationRepository
        with tempfile.TemporaryDirectory() as folder:
            db = Store(Path(folder) / 'reminder.sqlite3')
            stamp = dt.datetime.now(dt.timezone.utc)
            locations = {}
            for kind, longitude in [('phone', 120), ('computer', 121)]:
                repo = LocationRepository(db, lambda: stamp, kind=kind)
                repo.enable('a' * 32)
                repo.report({'device_id': 'a' * 32, 'longitude': longitude, 'latitude': 30,
                    'accuracy_m': 30, 'observed_at': stamp.isoformat(), 'coordinate_system': 'GCJ-02', 'source': 'amap-' + kind})
                locations[kind] = repo
            store = ArtifactStore(folder)
            for kind, longitude in [('phone', 120), ('computer', 121)]:
                data = payload()
                data['map']['user_location'] = kind
                receipt = store.create(data)
                normalized = store.read(receipt['id'])['map']
                self.assertEqual(normalized['reference']['location'], [longitude, 30])
                self.assertEqual(normalized['reference']['kind'], 'user')
                self.assertNotIn('user_location', normalized)
                with patch('core.location.read_location', side_effect=AssertionError('history must not read live location')):
                    self.assertIn('reference-card', store.content(store.read(receipt['id'])))
            locations['phone'].disable()
            data = payload()
            data['map']['user_location'] = 'phone'
            receipt = store.create(data)
            normalized = store.read(receipt['id'])['map']
            self.assertEqual(normalized['reference']['location'], [121, 30])
            self.assertNotIn('location_update', receipt)
            locations['computer'].disable()
            receipt = store.create(data)
            normalized = store.read(receipt['id'])['map']
            self.assertIn('location-update?device=phone', receipt['markdown'])
            self.assertEqual(normalized['location_device'], 'phone')
            self.assertNotIn('reference', normalized)
            self.assertIn('定位', normalized['location_note'])
            self.assertFalse(locations['computer'].status()['usable'])

    def test_missing_stale_and_imprecise_reference_do_not_publish_user_coordinates(self):
        for changes in ({'user_location': 'phone'}, {'reference': {'name': '我的位置', 'kind': 'user',
                'location': [120, 30], 'observed_at': (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=7)).isoformat(), 'accuracy_m': 30}},
                {'reference': {'name': '我的位置', 'kind': 'user', 'location': [120, 30],
                    'observed_at': dt.datetime.now(dt.timezone.utc).isoformat(), 'accuracy_m': 1001}}):
            with self.subTest(changes=changes), tempfile.TemporaryDirectory() as folder:
                data = payload()
                data['map'].update(changes)
                data['map']['points'][0].update(distance='旧距离', distance_m=123, distance_kind='straight')
                store = ArtifactStore(folder)
                normalized = store.read(store.create(data)['id'])['map']
                self.assertNotIn('reference', normalized)
                self.assertNotIn('distance_m', normalized['points'][0])
                self.assertEqual(normalized['points'][0]['distance'], '')
                self.assertIn('定位', normalized['location_note'])
                self.assertFalse((Path(folder) / 'reminder.sqlite3').exists())

    def test_historic_transport_map_keeps_routes_without_rewriting_saved_data(self):
        with tempfile.TemporaryDirectory() as folder:
            store = ArtifactStore(folder)
            receipt = store.create(payload())
            path = store.root / (receipt['id'] + '.json')
            item = store.read(receipt['id'])
            item['map'].pop('intent')
            item['map'].update(scene='route', routes=[{'name': '历史公交', 'duration': '历史查询用时'}])
            saved = json.dumps(item, ensure_ascii=False)
            path.write_text(saved)
            content = store.content(store.read(receipt['id']))
            self.assertIn('历史公交', content)
            self.assertEqual(path.read_text(), saved)

    def test_rejects_malformed_transport_steps(self):
        for steps in ('错误', ['错误'], [{'line': '<script>'}] * 61):
            with self.subTest(steps=steps), self.assertRaises(ValueError):
                validate_map({'points': [{'location': [120, 30]}], 'routes': [{'steps': steps}]})

    def test_cli_html_roundtrip(self):
        with tempfile.TemporaryDirectory() as folder:
            process = subprocess.run([sys.executable, str(Path(__file__).resolve().parents[1] / 'chat_artifact.py'),
                                      '--base', folder, 'create-html', '--input', '-'],
                                     input=json.dumps({'title': '图表', 'html': '<h1>图表</h1>'}),
                                     text=True, capture_output=True)
            self.assertEqual(process.returncode, 0, process.stderr)
            receipt = json.loads(process.stdout)
            store = ArtifactStore(folder)
            self.assertEqual(store.content(store.read(receipt['id'])), '<h1>图表</h1>')

    def test_routes_apply_separate_sandbox_csp(self):
        with tempfile.TemporaryDirectory() as folder:
            store = ArtifactStore(folder)
            receipt = store.create(payload())
            from types import SimpleNamespace
            handler = SimpleNamespace(server=SimpleNamespace(store=SimpleNamespace(path=Path(folder) / 'test.sqlite3')))
            handler.reply = lambda *args, **kwargs: (args, kwargs)
            args, kwargs = routes.get(handler, receipt['path'] + '/content')
            self.assertEqual(args[0], 200)
            self.assertEqual(kwargs['headers']['Content-Security-Policy'], CONTENT_CSP)
            self.assertIn('sandbox allow-scripts', CONTENT_CSP)
            self.assertNotIn('allow-same-origin', CONTENT_CSP)
            self.assertEqual(routes.get(handler, '/api/chat-artifacts/' + '0' * 32)[0][0], 404)

    def test_search_looks_up_missing_coordinates_and_reports_skips(self):
        results = [
            {'queried_at': '2026-11-18T10:00:00Z', 'data': {'pois': [{'id': 'one'}, {'id': 'missing'}]}},
            {'data': {'pois': [{'id': 'one', 'name': '博物馆', 'location': '120.1,30.2'}]}},
            RuntimeError('暂时不可用'),
        ]
        with patch('app.amap.query', side_effect=results) as query:
            result = amap.search_map({'keywords': '博物馆', 'city': '杭州'})
        self.assertEqual(len(result['map']['points']), 1)
        self.assertIn('1 个地点未取得坐标', result['summary'])
        self.assertEqual(query.call_args_list[1].args[0], 'maps_search_detail')

    def test_tool_receipt_is_in_final_reply_even_when_model_omits_link(self):
        class Conversations:
            rows = []
            def record(self, ctx, role, content, metadata=None):
                self.rows.append((role, content))
            def claim_action(self, *args):
                return 'test-action', None
            def finish_action(self, *args):
                pass
        with tempfile.TemporaryDirectory() as folder:
            for missing_location, model_link in [(False, 'none'), (True, 'none'), (True, 'map'), (True, 'all')]:
                with self.subTest(missing_location=missing_location, model_link=model_link):
                    data = payload()
                    if missing_location: data['map']['user_location'] = 'phone'
                    receipt = ArtifactStore(folder).create(data)
                    answer = '已整理好地点。'
                    if model_link == 'map': answer += '\n' + receipt['markdown'].split('\n')[0]
                    if model_link == 'all': answer += '\n' + receipt['markdown']
                    responses = iter([
                        {'content': [{'type': 'tool_use', 'id': 'one', 'name': 'create_map_view', 'input': {}}]},
                        {'content': [{'type': 'text', 'text': answer}]},
                    ])
                    conversations = Conversations()
                    flow = ChatFlow(lambda *args: next(responses), [],
                                    {'create_map_view': lambda *args: {'artifact': receipt}}, conversations)
                    result = flow.run({'messages': [{'role': 'user', 'content': '展示地图'}]}, InvocationContext('test'))
                    self.assertIn(receipt['markdown'], result['content'][0]['text'])
                    self.assertIn(receipt['markdown'], conversations.rows[-1][1])
                    if missing_location:
                        self.assertEqual(result['content'][0]['text'].count(receipt['location_update']['url']), 1)


if __name__ == '__main__':
    unittest.main()
