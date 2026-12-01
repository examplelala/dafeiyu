"""Walking uses walking geometry, never the driving fallback or list truncation."""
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
from app import amap
from app.map_tools import tools


class WalkingTests(unittest.TestCase):
    def test_missing_mcp_geometry_uses_walking_api_and_matching_estimates(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, 'map-config.json').write_text(json.dumps({'web_key': 'private-walk-key'}))
            original = {'data': {'route': {'paths': [{'distance': '999', 'duration': '999', 'path': ''}]}}}
            data = {'status': '1', 'route': {'paths': [{'distance': '120', 'duration': '90', 'steps': [
                {'polyline': '120,30;120.001,30', 'distance': '120'}]}]}}
            opener = Mock();opener.open.return_value = io.BytesIO(json.dumps(data).encode())
            with patch('app.amap._query_mcp', return_value=original) as mcp, patch('app.driving.urllib.request.build_opener', return_value=opener):
                result = amap.query('maps_direction_walking', {'origin': '120,30', 'destination': '120.001,30'}, folder)
            self.assertEqual(mcp.call_args.args[0], 'maps_direction_walking')
            self.assertEqual(urllib.parse.urlsplit(opener.open.call_args.args[0]).path, '/v3/direction/walking')
            plan = result['data']['route']['paths'][0]
            self.assertEqual((plan['distance'], plan['duration']), ('120', '90'))
            self.assertEqual(len(plan['path']), 2)
            self.assertEqual(result['geometry_status'], 'available')
            self.assertNotIn('private-walk-key', json.dumps(result))

    def test_walking_tool_keeps_more_than_200_coordinates(self):
        path = [[120+i/100000, 30] for i in range(350)]
        result = {'tool': 'maps_direction_walking', 'geometry_status': 'available', 'data': {'route': {'paths': [{'path': path}]}}}
        with tempfile.TemporaryDirectory() as folder, patch('app.amap.query', return_value=result):
            handler = next(row[4] for row in tools(folder) if row[0] == 'amap_query')
            actual = handler({'tool': 'maps_direction_walking', 'arguments': {}}, None, '')
        self.assertEqual(actual['data']['route']['paths'][0]['path'], path)
