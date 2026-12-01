"""First-response multi-mode maps, preference ordering and partial transit paths."""
import copy
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from app.chat_artifacts import ArtifactStore
from app.map_schema import validate_map
from app import amap, transit

ORIGIN = {'name': '测试起点', 'location': [120, 30], 'city': '测试起点市'}
DESTINATION = {'name': '测试终点', 'location': [120.01, 30.01], 'city': '测试终点市'}
PATH = [[120, 30], [120.005, 30.002], [120.01, 30.01]]  # synthetic test geometry


def response(tool, data):
    return {'tool': tool, 'source': '独立测试数据', 'queried_at': '2026-11-28T01:00:00+08:00', 'data': data}


def providers(transit_duration='900', walk_distance='1200', transit_failure=False, partial=False):
    def query(tool, args, base=None, **kwargs):
        if tool == 'maps_direction_driving':
            return response(tool, {'route': {'paths': [{'distance': '2000', 'duration': '300', 'path': PATH}]}})
        if tool == 'maps_direction_walking':
            return response(tool, {'route': {'paths': [{'distance': walk_distance, 'duration': '1200', 'steps': [
                {'instruction': '测试步行路段', 'polyline': '120,30;120.005,30.002;120.01,30.01'}]}]}})
        if tool == 'maps_direction_transit_integrated':
            if transit_failure:
                raise RuntimeError('transport private-test-key')
            parts = [{'bus': {'buslines': [{'name': '测试公交', 'polyline': '120,30;120.001,30',
                'departure_stop': {'name': 'A站'}, 'arrival_stop': {'name': 'B站'}}]}}]
            if partial:
                parts += [{'railway': {'name': '测试列车', 'departure_stop': {'name': '测试火车站A'},
                    'arrival_stop': {'name': '测试火车站B'}}}, {'walking': {'distance': '100', 'steps': [
                        {'instruction': '测试终点步行', 'distance': '100', 'polyline': '121,31;121.001,31'}]}}]
            return response(tool, {'route': {'transits': [{'duration': transit_duration, 'distance': '2100',
                'walking_distance': '100', 'cost': '2', 'segments': parts}]}})
        raise AssertionError('Unexpected tool: ' + tool)
    return query


class OrderingTests(unittest.TestCase):
    def data(self, preferred=''):
        return {'intent': 'travel', 'preferred_mode': preferred,
            'points': [{'id': 'a', **ORIGIN}, {'id': 'b', **DESTINATION}], 'routes': [
                {'id': 'walk', 'mode': 'walking', 'duration': '20分钟'},
                {'id': 'bus', 'mode': 'transit', 'duration': '15分钟'},
                {'id': 'drive', 'mode': 'driving', 'duration': '5分钟'},
                {'id': 'unknown', 'mode': 'driving', 'duration': '未知'}]}

    def test_fastest_first_and_unknown_duration_is_last(self):
        self.assertEqual([r['id'] for r in validate_map(self.data())['routes']], ['drive', 'bus', 'walk', 'unknown'])

    def test_requested_mode_moves_to_front_without_hiding_other_modes(self):
        self.assertEqual([r['id'] for r in validate_map(self.data('公交'))['routes']], ['bus', 'drive', 'walk', 'unknown'])

    def test_numeric_seconds_override_formatted_minutes_and_zero_is_valid(self):
        data = self.data()
        data['routes'][0].update(duration_s=0, duration='用时未返回')
        data['routes'][1].update(duration_s=60, duration='未知')
        data['routes'] = [data['routes'][2], data['routes'][0], data['routes'][3], data['routes'][1]]
        self.assertEqual([r['id'] for r in validate_map(data)['routes']][:2], ['walk', 'bus'])

    def test_hours_seconds_and_ranges_are_compared_in_seconds(self):
        data = self.data()
        for route, duration in zip(data['routes'], ['1小时2分钟', '500秒', '约9–10分钟', '30分钟以上']):
            route['duration'] = duration
        self.assertEqual([r['id'] for r in validate_map(data)['routes']], ['bus', 'drive', 'walk', 'unknown'])

    def test_missing_preferred_mode_explains_fallback_instead_of_claiming_no_service(self):
        data = self.data('transit');data['routes'] = [data['routes'][0], data['routes'][2]]
        result = validate_map(data)
        self.assertEqual(result['routes'][0]['id'], 'drive')
        self.assertIn('公交', result['route_notice'])
        self.assertIn('按预计用时', result['route_notice'])

    def test_segment_geometry_survives_publication_without_joining_missing_middle(self):
        data = self.data()
        data['routes'] = [{'id': 'partial', 'mode': 'transit', 'duration_s': 900,
            'path_segments': [{'mode': 'transit', 'name': '第一段', 'path': [[120, 30], [120.001, 30]]},
                              {'mode': 'railway', 'name': '缺轨迹铁路', 'path': []},
                              {'mode': 'walking', 'name': '最后一段', 'path': [[121, 31], [121.001, 31]]}]}]
        with tempfile.TemporaryDirectory() as folder:
            store = ArtifactStore(folder)
            result = store.read(store.create({'kind': 'map', 'title': '分段测试', 'map': data})['id'])['map']
        route = result['routes'][0]
        self.assertEqual(route['geometry_status'], 'partial')
        self.assertEqual(route['path'], [])
        self.assertEqual(len(route['path_segments']), 3)
        self.assertIn('部分', route['note'])

    def test_reopening_normalized_map_does_not_duplicate_missing_mode_notice(self):
        data = self.data('transit');data['routes'] = [data['routes'][2]]
        data['mode_results'] = [{'mode': 'transit', 'status': 'failed', 'reason': '公交暂未查询成功。'}]
        result = validate_map(data)
        self.assertEqual(validate_map(result), result)

    def test_invalid_numeric_duration_is_rejected(self):
        for value in (-1, float('nan'), True):
            with self.subTest(value=value), self.assertRaises(ValueError):
                data = self.data();data['routes'][0]['duration_s'] = value
                validate_map(data)


class PlannerTests(unittest.TestCase):
    def plan(self, preferred='', **kwargs):
        from app.route_planner import plan_routes
        query = providers(**kwargs)
        with tempfile.TemporaryDirectory() as folder, patch('app.amap.query', side_effect=query) as mocked:
            result = plan_routes({'origin': ORIGIN, 'destination': DESTINATION, 'preferred_mode': preferred}, folder)
        return result['map'], mocked

    def test_first_request_queries_all_modes_and_publishes_fastest_first(self):
        result, calls = self.plan()
        self.assertEqual({c.args[0] for c in calls.call_args_list}, {
            'maps_direction_driving', 'maps_direction_transit_integrated', 'maps_direction_walking'})
        self.assertEqual([r['mode'] for r in result['routes']], ['driving', 'transit', 'walking'])
        self.assertEqual(result['routes'][0]['duration_s'], 300)
        self.assertTrue(result['routes'][0]['path'])

    def test_transit_can_be_fastest_without_any_mode_preference(self):
        result, _ = self.plan(transit_duration='100')
        self.assertEqual(result['routes'][0]['mode'], 'transit')

    def test_each_mode_uses_its_shortest_returned_plan_with_matching_geometry(self):
        from app.route_planner import plan_routes
        normal = providers()
        def query(tool, *args, **kwargs):
            result = normal(tool, *args, **kwargs)
            if tool == transit.TOOL:
                first = result['data']['route']['transits'][0]
                faster = copy.deepcopy(first);faster['duration'] = '100';faster['cost'] = '3'
                faster['segments'][0]['bus']['buslines'][0]['name'] = '测试快线'
                result['data']['route']['transits'].append(faster)
            return result
        with tempfile.TemporaryDirectory() as folder, patch('app.amap.query', side_effect=query):
            data = plan_routes({'origin': ORIGIN, 'destination': DESTINATION}, folder)['map']
        self.assertEqual(len(data['routes']), 3)
        self.assertEqual(data['routes'][0]['duration_s'], 100)
        self.assertEqual(data['routes'][0]['fare'], '约 3 元')
        self.assertEqual(data['routes'][0]['path_segments'][0]['name'], '测试快线')

    def test_bus_preference_changes_order_and_keeps_alternatives(self):
        result, _ = self.plan('transit')
        self.assertEqual([r['mode'] for r in result['routes']], ['transit', 'driving', 'walking'])

    def test_bus_failure_still_displays_available_routes_and_precise_reason(self):
        result, _ = self.plan('transit', transit_failure=True)
        self.assertEqual([r['mode'] for r in result['routes']], ['driving', 'walking'])
        self.assertIn('公交', result['route_notice'])
        self.assertIn('查询', result['route_notice'])
        self.assertNotIn('private-test-key', json.dumps(result))

    def test_far_walk_is_hidden_without_hiding_transit(self):
        result, _ = self.plan(walk_distance='6000')
        self.assertEqual([r['mode'] for r in result['routes']], ['driving', 'transit'])
        self.assertIn('步行', result['route_notice'])

    def test_explicit_walking_preference_can_show_long_walking_route(self):
        result, _ = self.plan('walking', walk_distance='6000')
        self.assertEqual(result['routes'][0]['mode'], 'walking')
        self.assertEqual(len(result['routes']), 3)

    def test_cross_city_keeps_correct_origin_city_and_destination_city(self):
        _, calls = self.plan()
        args = next(c.args[1] for c in calls.call_args_list if c.args[0] == 'maps_direction_transit_integrated')
        self.assertEqual((args['city'], args['cityd']), ('测试起点市', '测试终点市'))

    def test_intercity_partial_routes_are_kept_on_first_response(self):
        result, _ = self.plan('transit', partial=True)
        route = result['routes'][0]
        self.assertEqual(route['geometry_status'], 'partial')
        self.assertEqual(len([s for s in route['path_segments'] if s['path']]), 2)
        self.assertTrue(any('列车' in s.get('line', '') for s in route['steps']))
        self.assertEqual(route['duration_s'], 900)

    def test_unavailable_location_does_not_query_routes_or_invent_origin(self):
        from app.route_planner import plan_routes
        with tempfile.TemporaryDirectory() as folder, patch('app.amap.query') as calls:
            result = plan_routes({'destination': DESTINATION}, folder)['map']
            store = ArtifactStore(folder)
            receipt = store.create({'kind': 'map', 'title': '测试缺少定位', 'map': result})
            self.assertIn('location-update?device=phone', receipt['markdown'])
            self.assertEqual(receipt['location_update']['path'], '/location-update?device=phone')
            document = store.content(store.read(receipt['id']))
            self.assertIn('locationUpdate', document)
            self.assertIn('location-update?device=phone', document)
        calls.assert_not_called()
        self.assertEqual(len(result['points']), 1)
        self.assertEqual(result['routes'], [])
        self.assertIn('定位', result['location_note'])
        self.assertEqual(result['location_device'], 'phone')

    def test_all_query_failures_still_return_places_and_honest_explanation(self):
        from app.route_planner import plan_routes
        with tempfile.TemporaryDirectory() as folder, patch('app.amap.query', side_effect=RuntimeError('private-test-key')):
            data = plan_routes({'origin': ORIGIN, 'destination': DESTINATION, 'preferred_mode': 'transit'}, folder)['map']
        self.assertEqual(data['routes'], [])
        self.assertEqual(len(data['points']), 2)
        self.assertIn('没有可用路线', data['route_notice'])
        self.assertNotIn('private-test-key', json.dumps(data))

    def test_departure_date_and_time_are_forwarded_without_changing_cities(self):
        from app.route_planner import plan_routes
        with tempfile.TemporaryDirectory() as folder, patch('app.amap.query', side_effect=providers()) as calls:
            plan_routes({'origin': ORIGIN, 'destination': DESTINATION, 'date': '2026-11-29', 'time': '08:00'}, folder)
        args = next(c.args[1] for c in calls.call_args_list if c.args[0] == 'maps_direction_transit_integrated')
        self.assertEqual((args['date'], args['time'], args['city'], args['cityd']), ('2026-11-29', '08:00', ORIGIN['city'], DESTINATION['city']))

    def test_explicit_only_mode_excludes_other_queries(self):
        from app.route_planner import plan_routes
        with tempfile.TemporaryDirectory() as folder, patch('app.amap.query', side_effect=providers()) as calls:
            data = plan_routes({'origin': ORIGIN, 'destination': DESTINATION, 'modes': ['transit']}, folder)['map']
        self.assertEqual(calls.call_count, 1)
        self.assertEqual([r['mode'] for r in data['routes']], ['transit'])

    def test_no_service_is_distinguished_from_transport_failure(self):
        from app.route_planner import plan_routes
        from app.route_policy import NoRouteError
        normal = providers()
        def query(tool, *args, **kwargs):
            if tool == transit.TOOL:
                raise NoRouteError('no route')
            return normal(tool, *args, **kwargs)
        with tempfile.TemporaryDirectory() as folder, patch('app.amap.query', side_effect=query):
            data = plan_routes({'origin': ORIGIN, 'destination': DESTINATION, 'preferred_mode': 'transit'}, folder)['map']
        self.assertIn('公交暂无可用方案', data['route_notice'])
        self.assertNotIn('公交暂未查询成功', data['route_notice'])
        self.assertEqual(data['routes'][0]['mode'], 'driving')

    def test_cli_route_map_publishes_sorted_routes_in_one_call(self):
        import chat_artifact
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder)/'request.json'
            source.write_text(json.dumps({'origin': ORIGIN, 'destination': DESTINATION, 'preferred_mode': 'transit'}))
            output = io.StringIO()
            with patch.object(sys, 'argv', ['chat_artifact.py', '--base', folder, 'route-map', '--input', str(source)]), \
                    patch('app.amap.query', side_effect=providers()), contextlib.redirect_stdout(output):
                chat_artifact.main()
            receipt = json.loads(output.getvalue())
            data = ArtifactStore(folder).read(receipt['id'])['map']
            self.assertEqual([r['mode'] for r in data['routes']], ['transit', 'driving', 'walking'])
            self.assertIn('/artifacts/', receipt['markdown'])

    def test_first_tool_response_contains_map_even_when_final_model_text_omits_link(self):
        from app.map_tools import tools
        from core.application.chat import ChatFlow
        from core.contracts import InvocationContext
        class Conversations:
            def record(self, *args, **kwargs): pass
            def claim_action(self, *args): return 'route-test', None
            def finish_action(self, *args): pass
        with tempfile.TemporaryDirectory() as folder:
            handler = next(row[4] for row in tools(folder) if row[0] == 'amap_route_map')
            replies = iter([
                {'content': [{'type': 'tool_use', 'id': 'one', 'name': 'amap_route_map', 'input': {
                    'origin': ORIGIN, 'destination': DESTINATION, 'preferred_mode': 'transit'}}]},
                {'content': [{'type': 'text', 'text': '已整理路线。'}]}])
            flow = ChatFlow(lambda *args: next(replies), [], {'amap_route_map': handler}, Conversations())
            with patch('app.amap.query', side_effect=providers()) as calls:
                reply = flow.run({'messages': [{'role': 'user', 'content': '从我这里到目标，看一下公交'}]}, InvocationContext('test'))
            self.assertEqual(calls.call_count, 3)
            self.assertIn('/artifacts/', reply['content'][0]['text'])
            saved = next((Path(folder)/'chat-artifacts').glob('*.json'))
            self.assertEqual(json.loads(saved.read_text())['map']['routes'][0]['mode'], 'transit')


class TransitPartialTests(unittest.TestCase):
    def test_empty_railway_placeholder_is_not_a_real_missing_rail_leg(self):
        data = providers()('maps_direction_transit_integrated', {})['data']
        data['route']['transits'][0]['segments'][0]['railway'] = {'via_stops': [], 'alters': [], 'spaces': []}
        self.assertEqual(transit.geometry_status(data), 'available')
        self.assertTrue(all(part['mode'] != 'railway' for part in transit.route_parts(data['route']['transits'][0])))
        compact = transit.for_tool({'data': data})
        self.assertNotIn('railway', compact['data']['route']['transits'][0]['segments'][0])

    def test_public_wrapper_keeps_partial_web_result_including_railway(self):
        partial = providers(partial=True)('maps_direction_transit_integrated', {})
        original = {'tool': transit.TOOL, 'data': {'route': {'transits': [{'duration': '999', 'segments': []}]}}}
        with patch('app.amap._query_mcp', return_value=original), patch('app.transit.web_transit', return_value=partial):
            result = amap.query(transit.TOOL, {'origin': '120,30', 'destination': '121,31', 'city': 'A', 'cityd': 'B'})
        self.assertEqual(result['geometry_status'], 'partial')
        self.assertEqual(result['data']['route']['transits'][0]['duration'], '900')
        compact = transit.for_tool(result)
        self.assertIn('railway', compact['data']['route']['transits'][0]['segments'][1])
