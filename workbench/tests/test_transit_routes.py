"""Transit geometry, one Web fallback and honest degradation for missing paths."""
import copy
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
from app import amap, transit
from app.chat_artifacts import ArtifactStore

ARGS = {'origin': '120,30', 'destination': '120.004,30.004', 'city': '达州市', 'cityd': '达州市'}
WALK_TO_STOP = [{'instruction': '步行到 A 站', 'distance': '300', 'polyline': '120,30;120.001,30'},
                {'instruction': '继续步行到 A 站', 'distance': '100', 'polyline': '120.001,30;120.002,30.001'}]
BUS = {'name': '31路(测试环线)', 'distance': '1000', 'duration': '360',
       'departure_stop': {'name': 'A 站'}, 'arrival_stop': {'name': 'B 站'},
       'via_stops': [{'name': 'C 站'}], 'polyline': '120.002,30.001;120.003,30.002;120.004,30.003'}
WALK_TO_SHOP = {'distance': '120', 'duration': '90', 'steps': [
    {'instruction': '步行到目的地', 'distance': '120', 'polyline': '120.004,30.003;120.004,30.004'}]}


def transit_row(**changes):
    row = {'duration': '690', 'walking_distance': '420', 'cost': '2.0', 'segments': [
        {'walking': {'distance': '400', 'duration': '300', 'steps': copy.deepcopy(WALK_TO_STOP)},
         'bus': {'buslines': [copy.deepcopy(BUS)]}},
        {'walking': copy.deepcopy(WALK_TO_SHOP), 'bus': {'buslines': []}}]}
    row.update(changes)
    return row


def mcp_data(**changes):
    return {'route': {'origin': ARGS['origin'], 'destination': ARGS['destination'],
                      'transits': [transit_row(**changes)]}}


def mcp_result(**changes):
    return {'tool': transit.TOOL, 'queried_at': '2026-11-27T10:00:00Z', 'data': mcp_data(**changes)}


def web_data(**changes):
    return {'status': '1', 'route': {'origin': ARGS['origin'], 'destination': ARGS['destination'],
            'transits': [transit_row(**changes)]}}


def strip_geometry(data):
    """Mimic the MCP response, which has instructions but no polylines or fares."""
    data = copy.deepcopy(data)
    row = data['route']['transits'][0]
    row.pop('cost', None)
    for segment in row['segments']:
        for step in (segment.get('walking') or {}).get('steps', []):
            step.pop('polyline', None)
        for line in (segment.get('bus') or {}).get('buslines', []):
            line.pop('polyline', None)
    return data


class TransitTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        (self.base / 'map-config.json').write_text(json.dumps({'web_key': 'private-fixture-key'}))

    def run_query(self, original=None, response=None, arguments=None, error=None):
        original = original if original is not None else {
            'tool': transit.TOOL, 'queried_at': '2026-11-27T10:00:00Z', 'data': strip_geometry(web_data())}
        opener = Mock()
        opener.open.return_value = io.BytesIO(json.dumps(response if response is not None else web_data()).encode())
        if error:
            opener.open.side_effect = error
        with patch('app.amap._query_mcp', return_value=original) as mcp, \
                patch('app.transit.urllib.request.build_opener', return_value=opener):
            result = amap.query(transit.TOOL, arguments or ARGS, self.base)
        return result, opener, mcp

    def test_mcp_without_polylines_uses_one_web_plan_for_paths_fares_and_stops(self):
        result, opener, _ = self.run_query()
        opener.open.assert_called_once()
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(opener.open.call_args.args[0]).query)
        self.assertEqual(query['extensions'], ['all'])
        self.assertEqual(query['key'], ['private-fixture-key'])
        self.assertEqual(query['city'], ['达州市'])
        self.assertEqual(query['cityd'], ['达州市'])
        self.assertLessEqual(opener.open.call_args.kwargs['timeout'], 12)
        row = result['data']['route']['transits'][0]
        self.assertEqual(row['cost'], '2.0')
        self.assertTrue(row['segments'][0]['bus']['buslines'][0]['polyline'])
        self.assertEqual(result['geometry_status'], 'available')
        self.assertTrue(result['fallback_used'])
        self.assertIn('公交', result['source'])
        self.assertNotIn('private-fixture-key', json.dumps(result))

    def test_complete_mcp_geometry_avoids_web(self):
        result, opener, _ = self.run_query(mcp_result())
        opener.open.assert_not_called()
        self.assertEqual(result['geometry_status'], 'available')

    def test_failed_web_keeps_original_plans_and_explains_missing_trajectory(self):
        for response in ({'status': '0', 'info': 'private-fixture-key'}, web_data(segments=[])):
            with self.subTest(response=response):
                result, opener, _ = self.run_query(response=response)
                opener.open.assert_called_once()
                self.assertEqual(result['geometry_status'], 'unavailable')
                self.assertEqual(result['data']['route']['transits'][0]['duration'], '690')
                self.assertIn('未取得路线轨迹', result['warning'])
                self.assertIn('未取得路线轨迹', result['data']['route']['transits'][0]['note'])
                self.assertNotIn('private-fixture-key', json.dumps(result))

    def test_transport_errors_hide_key_and_do_not_retry(self):
        result, opener, _ = self.run_query(error=OSError('https://restapi.amap.com/?key=private-fixture-key'))
        opener.open.assert_called_once()
        self.assertNotIn('private-fixture-key', json.dumps(result))
        self.assertIn('未取得路线轨迹', result['warning'])

    def test_missing_city_or_unknown_constraints_skip_web(self):
        result, opener, _ = self.run_query(arguments={'origin': '120,30', 'destination': '120.004,30.004'})
        opener.open.assert_not_called()
        self.assertIn('城市', result['warning'])
        result, opener, _ = self.run_query(arguments=dict(ARGS, ride_type='2'))
        opener.open.assert_not_called()
        self.assertIn('无法安全映射', result['warning'])

    def test_exhausted_budget_does_not_start_web_request(self):
        with patch('app.transit.remaining_tool_seconds', return_value=0):
            result, opener, _ = self.run_query()
        opener.open.assert_not_called()
        self.assertIn('时间已用完', result['warning'])

    def test_mcp_failure_can_recover_via_web_and_double_failure_is_safe(self):
        with patch('app.amap._query_mcp', side_effect=RuntimeError('private-fixture-key')), \
                patch('app.transit.web_transit', return_value={
                    'data': web_data(), 'queried_at': '2026-11-27T10:00:01Z',
                    'source': 'Web', 'fallback_used': True}):
            result = amap.query(transit.TOOL, ARGS, self.base)
        self.assertEqual(result['geometry_status'], 'available')
        with patch('app.amap._query_mcp', side_effect=RuntimeError('private-fixture-key')), \
                patch('app.transit.web_transit', side_effect=RuntimeError('private-fixture-key')):
            with self.assertRaises(RuntimeError) as ctx:
                amap.query(transit.TOOL, ARGS, self.base)
        self.assertNotIn('private-fixture-key', str(ctx.exception))

    def test_missing_walking_geometry_triggers_fallback(self):
        original = mcp_result()
        original['data']['route']['transits'][0]['segments'][0]['walking']['steps'][0]['polyline'] = '120,30'
        result, opener, _ = self.run_query(original)
        opener.open.assert_called_once()
        self.assertTrue(result['fallback_used'])

    def test_walking_only_last_segment_is_not_a_missing_bus(self):
        self.assertTrue(transit.geometry_ok(web_data()))

    def test_other_query_types_never_invoke_transit_fallback(self):
        with patch('app.amap._query_mcp', return_value={'data': {}}) as mcp, \
                patch('app.transit.web_transit') as web:
            self.assertEqual(amap.query('maps_text_search', {'keywords': '测试'}, self.base), {'data': {}})
        mcp.assert_called_once()
        web.assert_not_called()

    def test_tool_keeps_long_transit_polyline_instead_of_the_generic_size_cap(self):
        from app.map_tools import tools
        long_polyline = ';'.join('120.%05d,30' % i for i in range(1500))
        data = web_data()
        data['route']['transits'][0]['segments'][0]['bus']['buslines'][0]['polyline'] = long_polyline
        result = {'tool': transit.TOOL, 'source': 'Web', 'queried_at': '2026-11-27T10:00:00Z',
                  'geometry_status': 'available', 'data': data}
        handler = next(row[4] for row in tools(self.base) if row[0] == 'amap_query')
        with patch('app.amap.query', return_value=result):
            actual = handler({'tool': transit.TOOL, 'arguments': ARGS}, None, '')
        line = actual['data']['route']['transits'][0]['segments'][0]['bus']['buslines'][0]
        self.assertEqual(line['polyline'], long_polyline)
        self.assertEqual(actual['data']['route']['transits'][0]['cost'], '2.0')
        self.assertNotIn('private-fixture-key', json.dumps(actual))

    def test_map_without_path_marks_transit_route_as_degraded(self):
        with tempfile.TemporaryDirectory() as folder:
            store = ArtifactStore(folder)
            receipt = store.create({'kind': 'map', 'title': '公交降级测试', 'map': {
                'intent': 'travel',
                'points': [{'id': 'a', 'name': '起点', 'role': 'origin', 'location': [120, 30]},
                           {'id': 'b', 'name': '终点', 'role': 'destination', 'location': [120.004, 30.004]}],
                'routes': [{'name': '31路 · 公交', 'mode': 'transit', 'origin_id': 'a', 'destination_id': 'b',
                            'distance': '2.0 km', 'duration': '约 12 分钟'}]}})
            route = store.read(receipt['id'])['map']['routes'][0]
        self.assertIn('未取得路线轨迹', route['note'])


if __name__ == '__main__':
    unittest.main()
