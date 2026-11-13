"""HTTP regressions for repeat visits, small page payloads and on-demand details."""
import gzip
import http.client
import json
from pathlib import Path
import re
import sys
import tempfile
import threading
import unittest
import urllib.parse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from serve import Console
from app.routes import PET_HD_ANIMATIONS


class PageLoadingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.server = Console(('127.0.0.1', 0), self.base / 'work.sqlite3', allow_local=True)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.close, thread)

    def close(self, thread):
        self.server.shutdown()
        self.server.server_close()
        thread.join(2)

    def get(self, path, headers=None):
        connection = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)
        try:
            connection.request('GET', path, headers=headers or {})
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            connection.close()

    def test_revisit_reuses_versioned_assets_while_html_and_api_stay_fresh(self):
        status, headers, html = self.get('/')
        self.assertEqual(status, 200)
        self.assertEqual(headers['Cache-Control'], 'no-store')
        asset = re.search(rb'src="(/app\.js\?v=[a-f0-9]+)"', html)
        self.assertIsNotNone(asset)
        status, asset_headers, script = self.get(asset[1].decode())
        self.assertEqual(status, 200)
        self.assertIn('immutable', asset_headers['Cache-Control'])
        self.assertIn('private', asset_headers['Cache-Control'])
        self.assertNotIn(self.server.token.encode(), script)
        status, _, body = self.get(asset[1].decode(), {'If-None-Match': asset_headers['ETag']})
        self.assertEqual(status, 304)
        self.assertEqual(body, b'')
        self.assertEqual(self.get('/api/state?view=overview')[1]['Cache-Control'], 'no-store')

    def test_tank_page_and_pet_animations_are_served_from_the_local_runtime(self):
        status, _, html = self.get('/tank')
        self.assertEqual(status, 200)
        self.assertIn(self.server.token.encode(), html)
        self.assertIn(b'/tank.js', html)
        self.assertIn(b'/tank.css', html)
        self.assertEqual(self.get('/tank.css')[0], 200)
        self.assertEqual(self.get('/tank.js')[0], 200)
        name = urllib.parse.quote('待机呼吸休闲.webm')
        status, headers, body = self.get('/pet-assets/' + name)
        self.assertEqual(status, 200)
        self.assertEqual(headers['Content-Type'], 'video/webm')
        self.assertGreater(len(body), 1000)
        self.assertEqual(self.get('/pet-assets/' + name, {'If-None-Match': headers['ETag']})[0], 304)
        self.assertEqual(self.get('/pet-assets/..%2F..%2Fserve.py')[0], 404)
        self.assertEqual(self.get('/pet-assets/missing.webm')[0], 404)
        self.assertEqual(self.get('/pet-hd/..%2F..%2Fserve.py')[0], 404)
        self.assertEqual(self.get('/pet-hd/missing.webm')[0], 404)
        if (PET_HD_ANIMATIONS / '待机呼吸休闲.webm').is_file():
            status, headers, body = self.get('/pet-hd/' + name)
            self.assertEqual(status, 200)
            self.assertEqual(headers['Content-Type'], 'video/webm')
            self.assertGreater(len(body), 1000)

    def test_unversioned_assets_revalidate_instead_of_becoming_stale(self):
        status, headers, _ = self.get('/style.css')
        self.assertEqual(status, 200)
        self.assertIn('must-revalidate', headers['Cache-Control'])
        self.assertEqual(self.get('/style.css', {'If-None-Match': headers['ETag']})[0], 304)
        self.assertNotIn('immutable', self.get('/style.css?v=obsolete')[1]['Cache-Control'])

    def test_compression_reduces_transfer_and_honors_explicit_opt_out(self):
        _, plain_headers, plain = self.get('/app.js')
        status, headers, compressed = self.get('/app.js', {'Accept-Encoding': 'gzip'})
        self.assertEqual(status, 200)
        self.assertEqual(headers.get('Content-Encoding'), 'gzip')
        self.assertIn('Accept-Encoding', headers['Vary'])
        self.assertEqual(gzip.decompress(compressed), plain)
        self.assertLess(len(compressed), len(plain) / 2)
        _, headers, body = self.get('/app.js', {'Accept-Encoding': 'gzip;q=0, *;q=1'})
        self.assertNotIn('Content-Encoding', headers)
        self.assertEqual(body, plain)

    def test_page_summary_omits_long_turns_but_details_preserve_them(self):
        manager = self.server.auto
        task = manager.create({'title': '演示任务', 'prompt': '完整任务目标', 'cwd': str(self.base)})
        manager.start(task['id'], 1)
        turn = manager.begin_turn(task['id'])
        result = '完整执行产物。' * 4000
        manager.finish_turn(task['id'], turn, result=result)
        _, _, full_body = self.get('/api/state')
        _, _, summary_body = self.get('/api/state?view=auto')
        summary = json.loads(summary_body)
        self.assertEqual(summary['auto']['tasks'][0]['id'], task['id'])
        self.assertNotIn('result', summary['auto']['turns'][0])
        self.assertLess(len(summary_body), len(full_body) / 3)
        status, _, body = self.get('/api/auto/' + task['id'])
        self.assertEqual(status, 200)
        detail = json.loads(body)
        self.assertEqual(detail['task']['prompt'], '完整任务目标')
        self.assertEqual(detail['turns'][0]['result'], result)
        self.assertEqual(self.get('/api/auto/missing')[0], 400)

    def test_history_page_does_not_download_unrelated_workbench_records(self):
        _, _, body = self.get('/api/state?view=codex')
        state = json.loads(body)
        self.assertEqual(state['auto']['turns'], [])
        self.assertEqual(state['runs'], [])
        self.assertEqual(state['task_view']['executions'], [])
        self.assertLess(len(body), 5000)

    def test_keep_alive_can_serve_another_request_on_the_same_connection(self):
        connection = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)
        try:
            for path in ('/style.css', '/api/state?view=codex'):
                connection.request('GET', path)
                response = connection.getresponse()
                self.assertEqual(response.version, 11)
                self.assertEqual(response.status, 200)
                response.read()
                self.assertIsNotNone(connection.sock)
        finally:
            connection.close()

    def test_rejected_post_closes_connection_with_unread_body(self):
        self.server.remote_password = 'test-password'
        self.server.allow_local = False
        connection = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)
        try:
            connection.request('POST', '/api/settings', json.dumps({'daily_limit': 5}),
                               {'Content-Type': 'application/json'})
            response = connection.getresponse()
            self.assertEqual(response.status, 401)
            self.assertEqual(response.getheader('Connection'), 'close')
            response.read()
            self.assertIsNone(connection.sock)
        finally:
            connection.close()


if __name__ == '__main__':
    unittest.main()
