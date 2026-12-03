"""Independent platform pipelines, verified cities and generic safe rendering."""
import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import subprocess
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.food_service import explore, validate_request, query_summary
from app.food_views import render_food_results


class FoodExploreTests(unittest.TestCase):
    def request(self):
        return {'city_name': '达州', 'food_keyword': '拌饭', 'deal_keyword': '老菜馆'}

    def fixture(self, request):
        name, args = request['tool'], request['arguments']
        if name == 'nearby_food' and args['operation'] == 'search':
            return {'ok': True, 'data': {'status': 'success', 'shops': [
                {'poi_id': 'demo', 'name': '模拟分店', 'distance': '500m'}],
                'location': {'requested': {'lat': 31.123456789, 'lng': 107.123456789}}}}
        if name == 'nearby_food':
            return {'ok': True, 'data': {'status': 'partial', 'shop': {'name': '模拟分店'},
                'categories': [{'name': '模拟菜单', 'items': [{'name': '模拟商品', 'price': 12}]}],
                'completeness': {'status': 'partial'}}}
        if args['operation'] == 'nearby':
            return {'ok': True, 'data': {'status': 'success', 'shops': [
                {'name': '未标团购', 'url': 'https://www.dianping.com/shop/demo_A', 'hasDeal': False},
                {'name': '有团购标记', 'url': 'https://www.dianping.com/shop/demo_B', 'hasDeal': True}]}}
        return {'ok': True, 'data': {'name': '有团购标记', 'url': args['shop_url'], 'coupons': [
            {'title': '200元代金券', 'price': '158', 'tags': ['限用一张']}], 'meals': []}}

    def test_verified_cities_are_reused_and_unknown_city_is_not_guessed(self):
        self.assertEqual(validate_request(self.request())['city_id'], 251)
        for change in [{'city_name': '未知城市'}, {'city_id': 8}, {'limit': 100}, {'menu_limit': -1}]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate_request(dict(self.request(), **change))

    def test_independent_searches_overlap_and_details_follow_selected_ids(self):
        barrier = threading.Barrier(2)
        calls = []
        def call(request):
            calls.append(copy.deepcopy(request))
            if request['arguments']['operation'] in ('search', 'nearby'):
                barrier.wait(timeout=2)
            return self.fixture(request)
        cleanups = []
        result = explore(self.request(), query_fn=call, cleanup_fn=lambda p: cleanups.append(p) or {'ok': True}, publish=False)
        self.assertEqual(cleanups, [['mt', 'dp']])
        menu = next(r for r in calls if r['arguments']['operation'] == 'menu')['arguments']
        self.assertEqual(menu['poi_id'], 'demo')
        self.assertEqual(menu['lat'], 31.123456789)
        detail = next(r for r in calls if r['arguments']['operation'] == 'shop')['arguments']
        self.assertTrue(detail['shop_url'].endswith('demo_B'))
        self.assertEqual(len(calls), 4)
        self.assertEqual(result['status'], 'partial')

    def test_platform_failure_keeps_other_results_and_always_closes_owned_browsers(self):
        cleanup = []
        def call(request):
            if request['tool'] == 'nearby_food':
                raise RuntimeError('simulated failure')
            return self.fixture(request)
        result = explore(self.request(), query_fn=call, cleanup_fn=lambda p: cleanup.append(p) or {'ok': True}, publish=False)
        self.assertFalse(result['ok']); self.assertEqual(result['status'], 'partial')
        self.assertEqual(result['food_search']['error_code'], 'query_failed')
        self.assertTrue(result['deals_search']['ok']); self.assertEqual(len(cleanup), 1)

    def test_food_only_does_not_need_city_or_launch_dianping(self):
        calls = []
        result = explore({'food_keyword': '咖啡', 'menu_limit': 0},
            query_fn=lambda r: calls.append(r) or self.fixture(r), cleanup_fn=lambda p: {'platforms': p}, publish=False)
        self.assertEqual(len(calls), 1)
        self.assertEqual(result['browser_cleanup']['platforms'], ['mt'])

    def test_verification_is_not_counted_as_successful_detail_and_keeps_selected_shop(self):
        def call(request):
            if request['tool'] == 'dianping_deals' and request['arguments']['operation'] == 'shop':
                return {'error': '平台要求人工验证', 'error_code': 'verification_required'}
            return self.fixture(request)
        result = explore(self.request(), query_fn=call, cleanup_fn=lambda p: {'ok': True}, publish=False)
        self.assertFalse(result['ok']);self.assertEqual(result['status'], 'partial')
        view = render_food_results(result)['html']
        self.assertIn('平台要求人工验证', view)
        self.assertIn('https://www.dianping.com/shop/demo_B', view)
        self.assertNotIn('200元代金券', view)

    def test_failed_search_does_not_follow_residual_shop_rows(self):
        calls = []
        def call(request):
            calls.append(request)
            return {'ok': False, 'error_code': 'verification_required', 'data': {
                'shops': [{'name': '残留结果', 'url': 'https://www.dianping.com/shop/demo'}]}}
        result = explore({'city_name': '达州', 'deal_keyword': '自助餐'}, query_fn=call,
                         cleanup_fn=lambda p: {'ok': True}, publish=False)
        self.assertEqual(len(calls), 1)
        self.assertFalse(result['ok']); self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['deals_details'], [])

    def test_detail_exception_keeps_search_and_stops_remaining_detail_attempts(self):
        calls = []
        def call(request):
            calls.append(request)
            if request['arguments']['operation'] == 'shop':
                raise RuntimeError('PRIVATE endpoint error')
            return self.fixture(request)
        result = explore({'city_name': '达州', 'deal_keyword': '自助餐', 'deal_limit': 2},
                         query_fn=call, cleanup_fn=lambda p: {'ok': True}, publish=False)
        self.assertEqual(len(calls), 2)
        self.assertTrue(result['deals_search']['ok'])
        self.assertEqual(len(result['deals_search']['data']['shops']), 2)
        self.assertEqual(result['status'], 'partial')
        summary = query_summary(result)
        self.assertEqual(summary['counts']['deal_details_attempted'], 1)
        self.assertEqual(summary['counts']['deal_details_read'], 0)
        self.assertNotIn('PRIVATE', json.dumps(result))
        self.assertIn('有团购标记', render_food_results(result)['html'])

    def test_false_ok_without_error_text_is_still_partial_and_visible(self):
        def call(request):
            if request['arguments']['operation'] == 'shop':
                return {'ok': False, 'error_code': 'verification_required'}
            return self.fixture(request)
        result = explore(self.request(), query_fn=call, cleanup_fn=lambda p: {'ok': True}, publish=False)
        self.assertFalse(result['ok']); self.assertEqual(result['status'], 'partial')
        self.assertIn('verification_required', render_food_results(result)['html'])

    def test_cleanup_exception_does_not_discard_obtained_data(self):
        def cleanup(platforms):
            raise RuntimeError('PRIVATE cleanup error')
        result = explore(self.request(), query_fn=self.fixture, cleanup_fn=cleanup, publish=False)
        self.assertTrue(result['deals_search']['ok'])
        self.assertFalse(result['browser_cleanup']['ok'])
        self.assertNotIn('PRIVATE', json.dumps(result))

    def test_cli_starts_from_an_unrelated_directory_without_pythonpath(self):
        script = Path(__file__).resolve().parents[1] / 'tools/food_explore.py'
        environment = {k: v for k, v in os.environ.items() if k != 'PYTHONPATH'}
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run([sys.executable, str(script)], input='{}', text=True,
                                    capture_output=True, cwd=directory, env=environment, timeout=15)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(result.stdout)['error_code'], 'query_failed')
        self.assertNotIn('Traceback', result.stderr)

    def test_generic_view_has_no_precise_coordinates_tokens_or_hardcoded_prices(self):
        result = explore(self.request(), query_fn=self.fixture, cleanup_fn=lambda p: {'ok': True}, publish=False)
        result['title'] = '咖啡与午餐 <script>bad()</script>'
        result['food_search']['data']['token'] = 'SECRET_DO_NOT_EXPORT'
        html = render_food_results(result)['html']
        for forbidden in ['31.123456789', '107.123456789', 'SECRET_DO_NOT_EXPORT', '<script>bad()</script>']:
            self.assertNotIn(forbidden, html)
        self.assertIn('200元代金券', html); self.assertIn('158', html)
        self.assertNotIn('抵 ¥100', html)

    def test_publish_uses_existing_artifact_store_in_isolated_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            result = explore(self.request(), query_fn=self.fixture, cleanup_fn=lambda p: {'ok': True}, base=Path(directory))
            self.assertEqual(result['artifact']['kind'], 'html')
            record = Path(directory) / 'chat-artifacts' / (result['artifact']['id'] + '.json')
            self.assertTrue(record.exists())
            self.assertEqual(json.loads(record.read_text(encoding='utf-8'))['title'], result['title'])


if __name__ == '__main__':
    unittest.main()
