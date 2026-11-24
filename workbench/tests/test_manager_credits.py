"""Balance aggregation and nonblocking polling; no real Manager/model requests."""
import http.client
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parents[2])]
from serve import Console
from app.manager_credits import ManagerCredits, balance_summary, read_balance


class CreditsTests(unittest.TestCase):
    def test_decimal_zero_and_duplicate_accounts_have_one_balance(self):
        groups = [{'id': None}, {'id': 1}]
        results = {'None': {'credits': {'a': 10.1, 'zero': 0, 'repeat': 5}, 'realms': {'a':'cn','zero':'cn','repeat':'cn'}, 'meta': {'repeat': {'cache_age': 20}}},
                   '1': {'credits': {'b': .2, 'repeat': 7}, 'realms': {'b':'global','repeat':'cn'}}}
        data = balance_summary(groups, results, 1000)
        self.assertEqual(data['balance'], 17.3)
        self.assertEqual(data['accounts'], 4)
        self.assertEqual(data['status'], 'ready')
        self.assertEqual(data['realms']['cn']['balance'], 17.1)
        self.assertEqual(data['realms']['global']['balance'], .2)

    def test_unknown_and_failed_pools_are_explicit_and_never_zero_filled(self):
        data = balance_summary([{'id': None}, {'id': 2}], {'None': {'credits': {'a': 50, 'missing': None}}}, 1000)
        self.assertEqual((data['status'], data['balance'], data['missing_accounts'], data['failed_groups']), ('partial', 50, 1, 1))
        for values in ({'a': None}, {'a': float('nan')}, {'a': True}, {'a': 'secret'}):
            with self.assertRaises(ValueError):
                balance_summary([{'id': None}], {'None': {'credits': values}}, 1000)

    def test_unknown_realm_is_never_assumed_domestic_and_region_failure_is_not_zero(self):
        data = balance_summary([{'id': None}], {'None': {'credits': {'a': 50}}}, 1000)
        self.assertEqual(data['realms']['unknown']['balance'], 50)
        self.assertIsNone(data['realms']['cn']['balance'])
        self.assertIsNone(data['realms']['global']['balance'])
        self.assertEqual(data['status'], 'partial')
        data = balance_summary([{'id': None}], {'None': {'credits': {'a': 50, 'b': None},
                               'realms': {'a': 'cn', 'b': 'global'}}}, 1000)
        self.assertEqual(data['realms']['cn']['balance'], 50)
        self.assertEqual(data['realms']['cn']['status'], 'ready')
        self.assertIsNone(data['realms']['global']['balance'])
        self.assertEqual(data['realms']['global']['status'], 'error')

    def test_same_uid_in_different_realms_has_independent_balances(self):
        data = balance_summary([{'id': None}, {'id': 1}],
                               {'None': {'credits': {'same': 11}, 'realms': {'same': 'cn'}},
                                '1': {'credits': {'same': 22}, 'realms': {'same': 'global'}}}, 1000)
        self.assertEqual(data['balance'], 33)
        self.assertEqual(data['realms']['cn']['balance'], 11)
        self.assertEqual(data['realms']['global']['balance'], 22)

    def test_region_failure_retains_only_that_regions_previous_balance(self):
        groups = [{'id': None}]
        def summary(global_value):
            return balance_summary(groups, {'None': {'credits': {'a': 50, 'b': global_value},
                                                     'realms': {'a':'cn','b':'global'}}}, 1000)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'manager-readonly.key').write_text('wbt_fixture', encoding='utf-8')
            reader = ManagerCredits(root, loader=lambda token: summary(70))
            reader._refresh()
            reader.loader = lambda token: summary(None)
            reader._refresh()
            with reader._lock:
                data = reader._data
                self.assertEqual(data['realms']['cn']['status'], 'ready')
                self.assertEqual(data['realms']['global']['status'], 'stale')
                self.assertEqual(data['realms']['global']['balance'], 70)
            reader.close()

    def test_source_reads_all_enabled_managed_pools_without_forcing_upstream(self):
        calls = []
        def get(route, token, **kwargs):
            calls.append((route, kwargs))
            self.assertEqual(token, 'wbt_fixture')
            if route == '/api/upstreams':
                return {'items': [{'id': None, 'is_default': True}, {'id': 2, 'auth_dir': '/pool'},
                                  {'id': 3, 'auth_dir': '/disabled', 'enabled': False}, {'id': 4}]}
            uid='global' if 'upstream_id=' in route else 'cn'
            if route.startswith('/api/accounts') and not route.startswith('/api/accounts/refresh-credits'):
                return {'accounts':[{'uid':uid,'realm':uid}]}
            return {'credits':{uid:30 if uid=='global' else 20}}
        data = read_balance('wbt_fixture', get)
        self.assertEqual(data['balance'], 50)
        self.assertEqual(len(calls), 5)
        self.assertEqual(data['realms']['cn']['balance'], 20)
        self.assertEqual(data['realms']['global']['balance'], 30)
        for route, options in [call for call in calls if '/refresh-credits' in call[0]]:
            self.assertIn('force=false', route)
            self.assertTrue(options['post'])

    def test_slow_source_never_blocks_snapshot_and_refresh_is_coalesced(self):
        entered, release = threading.Event(), threading.Event()
        calls, clock = [], [0]
        def load(token):
            calls.append(token)
            entered.set()
            release.wait(2)
            return balance_summary([{'id': None}], {'None': {'credits': {'a': 123}}}, 1000)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'manager-readonly.key').write_text('wbt_fixture', encoding='utf-8')
            reader = ManagerCredits(root, loader=load, clock=lambda: clock[0])
            try:
                start = time.monotonic()
                data = reader.snapshot()
                self.assertLess(time.monotonic() - start, .1)
                self.assertTrue(data['refreshing'])
                self.assertTrue(entered.wait(1))
                for _ in range(5): reader.snapshot()
                self.assertEqual(len(calls), 1)
                release.set()
                for _ in range(100):
                    data = reader.snapshot()
                    if not data['refreshing']: break
                    time.sleep(.005)
                self.assertEqual(data['balance'], 123)
                clock[0] = 59
                reader.snapshot()
                self.assertEqual(len(calls), 1)
                clock[0] = 61
                reader.loader = lambda token: (_ for _ in ()).throw(OSError('secret details'))
                reader.snapshot()
                for _ in range(100):
                    data = reader.snapshot()
                    if not data['refreshing']: break
                    time.sleep(.005)
                self.assertEqual((data['status'], data['balance']), ('stale', 123))
                self.assertNotIn('secret', json.dumps(data))
                self.assertNotIn('wbt_fixture', json.dumps(data))
            finally:
                release.set()
                reader.close()


class CreditsHTTPTests(unittest.TestCase):
    def test_owner_login_and_protected_key_with_isolated_database(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            server = Console(('127.0.0.1', 0), root / 'fixture.sqlite3', remote_password='fixture-password')
            server.manager_credits.close()
            (root / 'manager-readonly.key').write_text('wbt_private', encoding='utf-8')
            server.manager_credits = ManagerCredits(root, loader=lambda token: balance_summary([{'id': None}], {'None': {'credits': {'a': 0}}}, 1000))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            def request(route, login=False):
                conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=5)
                try:
                    conn.request('GET', route, headers={'Cookie': 'reminder_session=' + server.session} if login else {})
                    response = conn.getresponse()
                    return response.status, response.read()
                finally:
                    conn.close()
            try:
                self.assertEqual(request('/api/manager/credits')[0], 401)
                for _ in range(100):
                    code, body = request('/api/manager/credits', True)
                    data = json.loads(body)
                    if not data['refreshing']: break
                    time.sleep(.005)
                self.assertEqual((code, data['balance']), (200, 0))
                self.assertNotIn(b'wbt_private', body)
                from urllib.parse import urlencode
                route = '/api/files/download?' + urlencode({'path': str(root / 'manager-readonly.key')})
                self.assertEqual(request(route, True)[0], 403)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(2)


if __name__ == '__main__':
    unittest.main()
