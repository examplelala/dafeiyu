"""Food queries: location policy, identity, structured menus and MCP failures."""
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import food_tools as food
from reminder_core import mcp_client as mcp
from core.contracts import InvocationContext
from tools import food_query


FIX = {'latitude': 31.2, 'longitude': 107.4, 'source': 'shared-computer',
       'accuracy_m': 30, 'observed_at': '2026-12-01T16:00:00+08:00'}


class FoodToolTests(unittest.TestCase):
    def setUp(self):
        self.ctx = InvocationContext('fish', user_text='查附近外卖')

    def test_all_food_operations_share_the_same_location_policy(self):
        for operation, extra in [('nearby', {}), ('search', {'keyword': '火锅'}),
                                 ('menu', {'poi_id': 'shop_A'}), ('reviews', {'poi_id': 'shop_A'})]:
            with self.subTest(operation=operation), \
                 patch.object(food, '_shared_fix', return_value=FIX), \
                 patch.object(food.mcp, 'call_tool', return_value={'ok': True, 'data': {}}) as call:
                result = food._meituan_food({'operation': operation, **extra}, self.ctx, 'k')
                args = call.call_args.args[2]
                self.assertEqual((args['lat'], args['lng']), (31.2, 107.4))
                self.assertEqual(result['data']['location_source'], 'shared-computer')
                self.assertEqual(result['data']['location_observed_at'], FIX['observed_at'])
                self.assertTrue(call.call_args.kwargs['raw'])

    def test_explicit_coordinates_override_shared_device(self):
        with patch.object(food, '_shared_fix') as fix, \
             patch.object(food.mcp, 'call_tool', return_value={'ok': True, 'data': {}}) as call:
            result = food._meituan_food({'lat': 0, 'lng': 0}, self.ctx, 'k')
        fix.assert_not_called()
        self.assertEqual(call.call_args.args[2], {'lat': 0, 'lng': 0})
        self.assertEqual(result['data']['location_source'], 'argument')

    def test_user_device_choice_is_honored_without_silent_fallback(self):
        with patch.object(food, '_shared_fix', return_value=FIX) as fix, \
             patch.object(food.mcp, 'call_tool', return_value={'ok': True, 'data': {}}):
            food._meituan_food({'location_source': 'computer'}, self.ctx, 'k')
        fix.assert_called_once_with('computer')

    def test_no_location_is_an_error_and_does_not_open_browser(self):
        with patch.object(food, '_shared_fix', return_value=None), \
             patch.object(food, '_update_link', return_value={'url': 'https://example.test/location', 'markdown': '[更新](https://example.test/location)'}), \
             patch.object(food.mcp, 'call_tool') as call:
            result = food._meituan_food({}, self.ctx, 'k')
        call.assert_not_called()
        self.assertTrue(result['needs_location'])
        self.assertEqual(result['error_code'], 'needs_location')
        self.assertIn('error', result)

    def test_partial_or_invalid_coordinates_never_silently_replace_user_intent(self):
        with patch.object(food.mcp, 'call_tool') as call:
            for args in [{'lat': 31}, {'lat': True, 'lng': 107},
                         {'lat': float('nan'), 'lng': 107}, {'lat': 31, 'lng': 181}]:
                with self.subTest(args=args), self.assertRaises(ValueError):
                    food._meituan_food(args, self.ctx, 'k')
        call.assert_not_called()

    def test_keyword_alone_cannot_choose_a_menu_branch(self):
        with patch.object(food.mcp, 'call_tool') as call, self.assertRaises(ValueError):
            food._meituan_food({'operation': 'menu', 'keyword': '火锅'}, self.ctx, 'k')
        call.assert_not_called()

    def test_reviews_require_a_selected_shop_before_any_network_call(self):
        with patch.object(food.mcp, 'call_tool') as call, self.assertRaises(ValueError):
            food._meituan_food({'operation': 'reviews'}, self.ctx, 'k')
        call.assert_not_called()

    def test_dianping_requires_city_and_preserves_explicit_city(self):
        with patch.object(food.mcp, 'call_tool', return_value={'ok': True, 'data': {}}) as call:
            result = food._dianping_deals({'keyword': '火锅'}, self.ctx, 'k')
            self.assertEqual(result['error_code'], 'needs_city')
            call.assert_not_called()
            food._dianping_deals({'city_id': 1}, self.ctx, 'k')
            self.assertEqual(call.call_args.args[2], {'city_id': 1})

    def test_large_menu_stays_structured_and_reports_actual_truncation(self):
        original = {'ok': True, 'data': {'shop': {'poi_id': 'shop_A'},
            'categories': [{'name': '模拟分类', 'items': [
                {'spu_id': str(i), 'name': '模拟商品' * 15, 'skus': [
                    {'sku_id': str(i), 'spec': '模拟规格' * 20, 'price': 12}]} for i in range(100)]}],
            'completeness': {'status': 'partial', 'returned_items': 100}}}
        result = food._food_result(original)
        data = result['data']
        self.assertIn('categories', data)
        self.assertTrue(data['truncated'])
        self.assertEqual(data['shop']['poi_id'], 'shop_A')
        self.assertEqual(data['completeness']['available_items'], 100)
        count = sum(len(c['items']) for c in data['categories'])
        self.assertEqual(data['completeness']['returned_items'], count)
        self.assertGreater(count, 0)
        self.assertLess(len(json.dumps(result, ensure_ascii=False)), mcp.MAX_OUTPUT)
        self.assertEqual(len(original['data']['categories'][0]['items']), 100)

    def test_structured_upstream_failure_survives_normalization(self):
        payload = {'error': {'message': '平台限制', 'data': {
            'error_code': 'platform_restricted', 'http_status': 403}}}
        result = mcp._normalize(payload)
        self.assertEqual(result['error_code'], 'platform_restricted')
        self.assertEqual(result['details']['http_status'], 403)

    def test_remaining_budget_is_forwarded_to_windows_browser(self):
        with patch.object(mcp, '_budget', return_value=2), \
             patch.object(mcp, '_dispatch', return_value={'result': {}}) as dispatch:
            mcp.call_tool(mcp.MEITUAN, 'mt_search_food', {'keyword': '火锅'})
        self.assertEqual(dispatch.call_args.args[2]['_timeout_ms'], 1850)

    def test_exhausted_budget_does_not_start_a_request(self):
        with patch.object(mcp, '_budget', return_value=0.1), patch.object(mcp, '_dispatch') as dispatch:
            result = mcp.call_tool(mcp.MEITUAN, 'mt_search_food', {'keyword': '火锅'})
        dispatch.assert_not_called()
        self.assertEqual(result['error_code'], 'timeout')

    def test_windows_food_endpoint_does_not_take_wsl_bridge(self):
        with patch.object(mcp.os, 'name', 'nt'), \
             patch.object(mcp._wsl, 'on_windows', return_value=True), \
             patch.object(mcp, '_bridge') as bridge, \
             patch.object(mcp, '_call_direct', return_value={'result': {}}) as direct:
            mcp._dispatch(mcp.MEITUAN, 'mt_search_food', {}, 2)
        bridge.assert_not_called()
        direct.assert_called_once()

    def test_cli_translates_paths_without_shell_interpolation(self):
        command = food_query.windows_bridge_command('/mnt/f/project with spaces/food_query.py', 'E:/Python3.10/python.exe')
        self.assertEqual(command, ['/mnt/e/Python3.10/python.exe', 'F:/project with spaces/food_query.py'])
        with self.assertRaises(ValueError):
            food_query.windows_bridge_command('/home/user/query.py')

    def test_cli_rejects_unrelated_tools_without_spawning_windows(self):
        with patch.object(food_query.subprocess, 'run') as run:
            result = food_query.query({'tool': 'shell', 'arguments': {'command': 'echo bad'}})
        run.assert_not_called()
        self.assertEqual(result['error_code'], 'invalid_arguments')

    def test_registry_and_windows_cli_use_same_food_handlers(self):
        from app import external_tools
        specs = {spec[0]: spec[4] for spec in external_tools.tools()}
        self.assertIs(specs['nearby_food'], food._meituan_food)
        self.assertIs(specs['dianping_deals'], food._dianping_deals)
        with patch.object(food_query.os, 'name', 'nt'), \
             patch.object(food.mcp, 'call_tool', return_value={'ok': True, 'data': {}}) as call:
            result = food_query.query({'tool': 'dianping_deals', 'arguments': {'city_id': 251}})
        self.assertTrue(result['ok'])
        self.assertEqual(call.call_args.args[1:3], ('dp_nearby_deals', {'city_id': 251}))

    @unittest.skipIf(sys.platform == 'win32', 'WSL bridge is exercised on Linux')
    def test_cli_wsl_uses_windows_localhost_and_keeps_utf8_output(self):
        with patch.object(food_query.os, 'name', 'posix'), \
             patch.object(food_query.subprocess, 'run') as run:
            run.return_value.stdout = json.dumps({'ok': True, 'data': {'name': '模拟分店'}}, ensure_ascii=False).encode()
            result = food_query.query({'tool': 'nearby_food', 'arguments': {'operation': 'search', 'keyword': '火锅'}})
        self.assertEqual(result['data']['name'], '模拟分店')
        self.assertNotIn('shell', run.call_args.kwargs)


if __name__ == '__main__':
    unittest.main()
