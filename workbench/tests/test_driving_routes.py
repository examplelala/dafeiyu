"""Driving geometry, atomic Web fallback and unambiguous travel origins."""
import copy
import datetime as dt
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
import urllib.parse
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from app import amap, driving
from app.chat_artifacts import ArtifactStore

ARGS = {'origin': '120,30', 'destination': '120.002,30.001'}
# Synthetic connected road sections for tests only.
STEPS = [{'instruction': '测试路段一', 'polyline': '120,30;120.001,30', 'distance': '100'},
         {'instruction': '测试路段二', 'polyline': '120.001,30;120.002,30.001', 'distance': '150'}]


def mcp_result(**changes):
    return {'tool': 'maps_direction_driving', 'queried_at': '2026-11-27T10:00:00Z',
            'data': {'route': {'paths': [{'distance': '999', 'duration': '999', 'path': '', **changes}]}}}


def web_data(**changes):
    return {'status': '1', 'route': {'origin': ARGS['origin'], 'destination': ARGS['destination'],
            'paths': [{'distance': '250', 'duration': '120', 'steps': copy.deepcopy(STEPS), **changes}]}}


class DrivingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        (self.base / 'map-config.json').write_text(json.dumps({'web_key': 'private-fixture-key'}))

    def run_query(self, original=None, response=None, arguments=None, error=None):
        original = original if original is not None else mcp_result()
        opener = Mock()
        opener.open.return_value = io.BytesIO(json.dumps(response if response is not None else web_data()).encode())
        if error:
            opener.open.side_effect = error
        with patch('app.amap._query_mcp', return_value=original) as mcp, \
                patch('app.driving.urllib.request.build_opener', return_value=opener):
            result = amap.query('maps_direction_driving', arguments or ARGS, self.base)
        return result, opener, mcp

    def test_complete_mcp_step_geometry_avoids_web_and_deduplicates_boundaries(self):
        original = mcp_result(steps=copy.deepcopy(STEPS))
        result, opener, _ = self.run_query(original)
        opener.open.assert_not_called()
        self.assertEqual(result['geometry_status'], 'available')
        self.assertEqual(result['data']['route']['paths'][0]['path'], [[120, 30], [120.001, 30], [120.002, 30.001]])
        self.assertEqual(original['data']['route']['paths'][0]['path'], '')
        self.assertEqual(result['data']['route']['paths'][0]['distance'], '999')

    def test_empty_path_uses_one_web_plan_for_geometry_metrics_and_instructions(self):
        args = dict(ARGS, strategy='2', waypoints='120.001,30', avoidpolygons='120,30;120.001,30;120.001,30.001;120,30.001')
        result, opener, _ = self.run_query(arguments=args)
        opener.open.assert_called_once()
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(opener.open.call_args.args[0]).query)
        self.assertEqual(query['extensions'], ['all'])
        self.assertEqual(query['key'], ['private-fixture-key'])
        self.assertEqual(query['strategy'], ['2'])
        self.assertEqual(query['waypoints'], [args['waypoints']])
        self.assertEqual(query['avoidpolygons'], [args['avoidpolygons']])
        self.assertLessEqual(opener.open.call_args.kwargs['timeout'], 12)
        plan = result['data']['route']['paths'][0]
        self.assertEqual((plan['distance'], plan['duration']), ('250', '120'))
        self.assertEqual(plan['steps'][0]['instruction'], '测试路段一')
        self.assertEqual(len(plan['path']), 3)
        self.assertTrue(result['fallback_used'])
        self.assertIn('Web', result['source'])
        self.assertNotIn('private-fixture-key', json.dumps(result))

    def test_empty_top_path_can_use_complete_top_polyline_without_web(self):
        result, opener, _ = self.run_query(mcp_result(polyline=STEPS[0]['polyline']))
        self.assertEqual(result['geometry_status'], 'available')
        opener.open.assert_not_called()

    def test_partial_or_disconnected_geometry_triggers_fallback(self):
        disconnected = copy.deepcopy(STEPS)
        disconnected[1]['polyline'] = '121,31;121.1,31.1'
        for steps in ([STEPS[0], {'instruction': '缺几何的路段'}], disconnected):
            with self.subTest(steps=steps):
                result, opener, _ = self.run_query(mcp_result(steps=steps))
                opener.open.assert_called_once()
                self.assertTrue(result['fallback_used'])
                self.assertEqual(result['data']['route']['paths'][0]['distance'], '250')

    def test_normal_junction_gap_does_not_discard_complete_amap_steps(self):
        steps = copy.deepcopy(STEPS)
        steps[1]['polyline'] = '120.0011,30;120.002,30.001'
        result, opener, _ = self.run_query(mcp_result(steps=steps))
        opener.open.assert_not_called()
        self.assertEqual(result['geometry_status'], 'available')
        self.assertEqual(len(result['data']['route']['paths'][0]['path']), 4)

    def test_failed_web_keeps_only_original_plan_and_explains_missing_trajectory(self):
        for response in ({'status': '0', 'info': 'private-fixture-key'}, web_data(steps=[])):
            with self.subTest(response=response):
                result, opener, _ = self.run_query(response=response)
                opener.open.assert_called_once()
                self.assertEqual(result['geometry_status'], 'unavailable')
                self.assertEqual(result['data']['route']['paths'][0]['distance'], '999')
                self.assertEqual(result['data']['route']['paths'][0]['path'], [])
                self.assertIn('未取得路线轨迹', result['warning'])
                self.assertNotIn('private-fixture-key', json.dumps(result))

    def test_transport_errors_hide_key_and_do_not_retry(self):
        result, opener, _ = self.run_query(error=OSError('https://restapi.amap.com/?key=private-fixture-key'))
        opener.open.assert_called_once()
        self.assertNotIn('private-fixture-key', json.dumps(result))
        self.assertIn('未取得路线轨迹', result['warning'])

    def test_missing_key_or_unknown_constraints_do_not_change_route_constraints(self):
        (self.base / 'map-config.json').write_text('{}')
        result, opener, _ = self.run_query()
        opener.open.assert_not_called()
        self.assertIn('未取得路线轨迹', result['warning'])
        result, opener, _ = self.run_query(arguments=dict(ARGS, vehicle_height='4'))
        opener.open.assert_not_called()
        self.assertIn('无法安全映射', result['warning'])

    def test_exhausted_budget_does_not_start_web_request(self):
        with patch('app.driving.remaining_tool_seconds', return_value=0):
            result, opener, _ = self.run_query()
        opener.open.assert_not_called()
        self.assertIn('时间已用完', result['warning'])

    def test_mcp_failure_can_recover_via_web_and_double_failure_is_safe(self):
        with patch('app.amap._query_mcp', side_effect=RuntimeError('private-fixture-key')), \
                patch('app.driving.web_driving', return_value={
                    'data': web_data(), 'queried_at': '2026-11-27T10:00:01Z', 'source': 'Web', 'fallback_used': True}):
            result = amap.query('maps_direction_driving', ARGS, self.base)
        self.assertEqual(result['geometry_status'], 'available')
        with patch('app.amap._query_mcp', side_effect=RuntimeError('private-fixture-key')), \
                patch('app.driving.web_driving', side_effect=RuntimeError('private-fixture-key')):
            with self.assertRaises(RuntimeError) as ctx:
                amap.query('maps_direction_driving', ARGS, self.base)
        self.assertNotIn('private-fixture-key', str(ctx.exception))

    def test_other_query_types_never_invoke_driving_fallback(self):
        with patch('app.amap._query_mcp', return_value={'data': {}}) as mcp, patch('app.driving.web_driving') as web:
            self.assertEqual(amap.query('maps_text_search', {'keywords': '测试'}, self.base), {'data': {}})
        mcp.assert_called_once()
        web.assert_not_called()

    def test_tool_keeps_long_path_instead_of_silently_capping_it_at_200_points(self):
        from app.map_tools import tools
        path = [[120 + i/100000, 30] for i in range(350)]
        result = driving.normalize(mcp_result(path=path, steps=STEPS))
        handler = next(row[4] for row in tools(self.base) if row[0] == 'amap_query')
        with patch('app.amap.query', return_value=result):
            actual = handler({'tool': 'maps_direction_driving', 'arguments': ARGS}, None, '')
        plan = actual['data']['route']['paths'][0]
        self.assertEqual(plan['path'], path)
        self.assertNotIn('polyline', plan['steps'][0])
        self.assertEqual(plan['steps'][0]['instruction'], STEPS[0]['instruction'])


class TravelEndpointTests(unittest.TestCase):
    def publish(self, changes):
        with tempfile.TemporaryDirectory() as folder:
            store = ArtifactStore(folder)
            receipt = store.create({'kind': 'map', 'title': '独立测试', 'map': {
                'intent': 'travel', 'points': [{'id': 'shop', 'name': '测试目的地', 'role': 'destination', 'location': [120.002, 30.001]}],
                'reference': {'name': '测试参照点', 'location': [120, 30]},
                'routes': [{'name': '驾车', 'mode': 'driving', 'path': ''}], **changes}})
            return store.read(receipt['id'])['map']

    def test_valid_reference_becomes_visible_linked_origin_and_missing_path_is_labelled(self):
        result = self.publish({})
        self.assertEqual(len(result['points']), 2)
        self.assertEqual(result['points'][1]['role'], 'origin')
        self.assertEqual(result['routes'][0]['origin_id'], result['points'][1]['id'])
        self.assertEqual(result['routes'][0]['destination_id'], 'shop')
        self.assertEqual(result['routes'][0]['path'], [])
        self.assertIn('未取得路线轨迹', result['routes'][0]['note'])

    def test_existing_origin_is_reused_without_reversing_destination_first_input(self):
        result = self.publish({'points': [
            {'id': 'shop', 'name': '测试目的地', 'role': 'destination', 'location': [120.002, 30.001]},
            {'id': 'start', 'name': '指定起点', 'role': 'origin', 'location': [121, 31]}]})
        self.assertEqual(len(result['points']), 2)
        self.assertEqual(result['routes'][0]['origin_id'], 'start')
        self.assertEqual(result['routes'][0]['destination_id'], 'shop')

    def test_current_user_reference_adds_origin_with_location_metadata(self):
        stamp = dt.datetime.now(dt.timezone.utc).isoformat()
        result = self.publish({'reference': {'kind': 'user', 'name': '我的位置（测试定位）',
            'location': [120, 30], 'accuracy_m': 30, 'observed_at': stamp}})
        start = next(point for point in result['points'] if point['role'] == 'origin')
        self.assertEqual(start['location'], [120, 30])
        self.assertEqual(start['details'][0]['value'], stamp)
        self.assertEqual(result['routes'][0]['origin_id'], start['id'])

    def test_multi_destination_requires_explicit_route_associations(self):
        with self.assertRaisesRegex(ValueError, 'destination_id'):
            self.publish({'points': [{'id': 'a', 'location': [120, 31]}, {'id': 'b', 'location': [121, 31]}]})

    def test_multiple_origins_are_not_guessed(self):
        with self.assertRaisesRegex(ValueError, 'origin_id'):
            self.publish({'points': [{'id': 'a', 'role': 'origin', 'location': [120, 31]},
                                     {'id': 'b', 'role': 'origin', 'location': [121, 31]}]})

    def test_target_at_reference_coordinate_keeps_distinct_start_and_destination(self):
        result = self.publish({'reference': {'name': '测试目的地', 'location': [120.002, 30.001]}})
        self.assertEqual(len(result['points']), 2)
        self.assertNotEqual(result['routes'][0]['origin_id'], result['routes'][0]['destination_id'])
        self.assertEqual(result['points'][0]['role'], 'destination')

    def test_stale_user_reference_does_not_create_an_origin(self):
        result = self.publish({'reference': {'kind': 'user', 'name': '我的位置', 'location': [120, 30],
            'accuracy_m': 30, 'observed_at': (dt.datetime.now(dt.timezone.utc)-dt.timedelta(hours=7)).isoformat()}})
        self.assertNotIn('reference', result)
        self.assertEqual(len(result['points']), 1)
        self.assertFalse(result['routes'][0]['origin_id'])
        self.assertIn('定位', result['location_note'])

    def test_position_maps_do_not_add_origins_or_transport(self):
        result = self.publish({'intent': 'position'})
        self.assertEqual(len(result['points']), 1)
        self.assertEqual(result['routes'], [])


if __name__ == '__main__':
    unittest.main()
