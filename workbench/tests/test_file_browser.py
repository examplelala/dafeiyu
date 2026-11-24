"""Real HTTP downloads and read-only boundaries, always using isolated files/DB."""
import hashlib
import http.client
import json
import os
from pathlib import Path
import sys
import tempfile
import subprocess
import threading
import time
import tracemalloc
import unittest
from unittest.mock import patch
from urllib.parse import urlencode, quote

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parents[2])]
from serve import Console
from app.file_browser import FileBrowser, FileError, normalize_windows
from app.file_transfer import byte_range, download, CHUNK_SIZE


class FileHTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix='dafeiyu-files-http-')
        cls.base = Path(cls.temp.name)
        cls.root = cls.base / 'documents'
        cls.root.mkdir()
        cls.note = cls.root / '中文 简历 #1.md'
        cls.note.write_text('# 原始文件\n<script>不是网页</script>', encoding='utf-8')
        cls.large = cls.root / 'large.bin'
        with cls.large.open('wb') as f:
            for _ in range(64):
                f.write(bytes(range(256)) * 256)
        (cls.root / 'empty.txt').touch()
        (cls.root / '.env').write_text('private', encoding='utf-8')
        (cls.root / 'public-access').mkdir()
        (cls.root / 'public-access' / 'config.json').write_text('{}')
        (cls.root / 'sub').mkdir()
        (cls.root / 'sub' / '面试.txt').write_text('search target', encoding='utf-8')
        cls.server = Console(('127.0.0.1', 0), cls.base / 'fixture.sqlite3', remote_password='test-files-password')
        cls.server.files.close()
        cls.server.files = FileBrowser(cls.base, volumes=[cls.root], shortcuts=[('测试资料', cls.root)])
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(3)
        cls.temp.cleanup()

    def call(self, route, *, method='GET', headers=None, body=None, login=True):
        conn = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)
        supplied = {'Cookie': 'reminder_session=' + self.server.session} if login else {}
        if body is not None:
            supplied.update({'Content-Type': 'application/json', 'X-Reminder-Token': self.server.token})
            body = json.dumps(body)
        supplied.update(headers or {})
        try:
            conn.request(method, route, body=body, headers=supplied)
            response = conn.getresponse()
            result = response.read()
            if response.getheader('Content-Type', '').startswith('application/json') and result:
                result = json.loads(result)
            return response.status, dict(response.getheaders()), result
        finally:
            conn.close()

    def file_url(self, name, path=None, **params):
        return '/api/files/' + name + '?' + urlencode({'path': str(path or self.note), **params})

    def test_login_required_for_every_file_endpoint_and_head(self):
        for endpoint in ('locations', 'list', 'download'):
            self.assertEqual(self.call(self.file_url(endpoint), login=False)[0], 401)
        self.assertEqual(self.call(self.file_url('download'), method='HEAD', login=False)[0], 401)
        self.assertEqual(self.call('/files', login=False)[0], 303)
        self.assertEqual(self.call('/api/files/locations', headers={'Host': 'bad.example'})[0], 403)

    def test_locations_listing_and_page_assets(self):
        code, _, data = self.call('/api/files/locations')
        self.assertEqual(code, 200)
        self.assertEqual(data['shortcuts'][0]['name'], '测试资料')
        code, _, data = self.call(self.file_url('list', self.root))
        self.assertEqual(code, 200, data)
        names = [item['name'] for item in data['entries']]
        self.assertIn(self.note.name, names)
        self.assertNotIn('.env', names)
        self.assertNotIn('public-access', names)
        self.assertEqual(data['breadcrumbs'][-1]['path'], str(self.root))
        self.assertTrue(data['entries'][0]['directory'])
        for url in ('/files', '/files.js', '/files.css', '/api/state?view=files'):
            self.assertEqual(self.call(url)[0], 200, url)

    def test_attachment_is_exact_original_with_unicode_name_and_no_gzip(self):
        code, headers, body = self.call(self.file_url('download'), headers={'Accept-Encoding': 'gzip'})
        self.assertEqual(code, 200)
        self.assertEqual(body, self.note.read_bytes())
        self.assertIn("filename*=UTF-8''" + quote(self.note.name, safe=''), headers['Content-Disposition'])
        self.assertEqual(headers['Content-Type'], 'application/octet-stream')
        self.assertEqual(headers['Accept-Ranges'], 'bytes')
        self.assertNotIn('Content-Encoding', headers)
        self.assertEqual(int(headers['Content-Length']), len(body))
        self.assertEqual(headers['X-Content-Type-Options'], 'nosniff')

    def test_ranges_suffix_open_end_oversize_and_multi(self):
        original = self.note.read_bytes()
        for value, expected in [('bytes=2-7', original[2:8]), ('bytes=2-', original[2:]),
                                ('bytes=-7', original[-7:]), ('bytes=0-99999', original)]:
            code, headers, body = self.call(self.file_url('download'), headers={'Range': value})
            self.assertEqual(code, 206, value)
            self.assertEqual(body, expected)
            self.assertEqual(int(headers['Content-Length']), len(expected))
            self.assertTrue(headers['Content-Range'].endswith('/' + str(len(original))))
        for value in ('bytes=99999-', 'bytes=-0', 'bytes=8-2'):
            code, headers, _ = self.call(self.file_url('download'), headers={'Range': value})
            self.assertEqual(code, 416)
            self.assertEqual(headers['Content-Range'], 'bytes */' + str(len(original)))
        for value in ('bytes=0-1,4-5', 'items=0-1', 'bytes=garbage'):
            code, _, body = self.call(self.file_url('download'), headers={'Range': value})
            self.assertEqual(code, 200)
            self.assertEqual(body, original)

    def test_if_range_changed_version_restarts_and_head_has_no_body(self):
        code, headers, body = self.call(self.file_url('download'), headers={'Range': 'bytes=1-', 'If-Range': '"old-version"'})
        self.assertEqual(code, 200)
        self.assertEqual(body, self.note.read_bytes())
        code, _, raw = self.call(self.file_url('download'), headers={'Range': 'bytes=1-', 'If-Range': headers['ETag']})
        self.assertEqual(code, 200 if headers['ETag'].startswith('W/') else 206)
        code, headers, body = self.call(self.file_url('download'), method='HEAD')
        self.assertEqual(code, 200)
        self.assertEqual(int(headers['Content-Length']), self.note.stat().st_size)
        self.assertEqual(body, b'')
        self.assertEqual(self.call(self.file_url('download', self.root / 'missing'), method='HEAD')[0], 404)

    def test_empty_files_and_original_large_transfer(self):
        code, headers, raw = self.call(self.file_url('download', self.root / 'empty.txt'))
        self.assertEqual((code, headers['Content-Length'], raw), (200, '0', b''))
        self.assertEqual(self.call(self.file_url('download', self.root / 'empty.txt'), headers={'Range': 'bytes=0-'})[0], 416)
        code, _, raw = self.call(self.file_url('download', self.large))
        self.assertEqual(code, 200)
        self.assertEqual(hashlib.sha256(raw).digest(), hashlib.sha256(self.large.read_bytes()).digest())

    def test_protected_outside_missing_directory_and_duplicate_paths(self):
        for path, expected in [(self.root / '.env', 403), (self.root / 'public-access' / 'config.json', 403),
                               (self.base / 'fixture.sqlite3', 403), (self.root / 'missing', 404), (self.root, 400)]:
            self.assertEqual(self.call(self.file_url('download', path))[0], expected, str(path))
        self.assertEqual(self.call(self.file_url('list', self.root, offset=-1))[0], 400)
        self.assertEqual(self.call(self.file_url('download') + '&path=other')[0], 400)
        self.assertEqual(self.call('/api/files/download?path=relative.txt')[0], 400)

    @unittest.skipIf(os.name == 'nt', 'POSIX symlink fixture')
    def test_link_to_protected_or_outside_never_downloads(self):
        for name, target in [('secret-link', self.root / '.env'), ('outside-link', self.base)]:
            link = self.root / name
            link.symlink_to(target)
            try:
                self.assertEqual(self.call(self.file_url('download', link))[0], 403)
            finally:
                link.unlink()

    @unittest.skipUnless(os.name == 'nt', 'Windows directory junctions')
    def test_windows_junction_to_protected_directory_is_denied(self):
        link = self.root / 'secret-junction'
        result = subprocess.run(['cmd', '/c', 'mklink', '/J', str(link), str(self.root / 'public-access')],
                                capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0)
        try:
            self.assertEqual(self.call(self.file_url('list', link))[0], 403)
            self.assertEqual(self.call(self.file_url('download', link / 'config.json'))[0], 403)
        finally:
            link.rmdir()

    @unittest.skipUnless(os.name == 'nt', 'Windows share-mode locking')
    def test_windows_open_writer_is_busy_and_download_blocks_new_writes(self):
        path = self.root / 'locking.txt'
        path.write_text('original', encoding='utf-8')
        with path.open('ab'):
            self.assertEqual(self.call(self.file_url('download', path))[0], 423)
        file, _ = self.server.files.open_file(str(path))
        try:
            with self.assertRaises(PermissionError):
                path.open('ab')
        finally:
            file.close()
        with path.open('ab') as file:
            file.write(b'changed')

    def test_search_needs_page_token_and_returns_nested_matches(self):
        endpoint = '/api/files/search'
        self.assertEqual(self.call(endpoint, method='POST', body={'path': str(self.root), 'query': '面试'}, headers={'X-Reminder-Token': ''})[0], 403)
        code, _, data = self.call(endpoint, method='POST', body={'path': str(self.root), 'query': '面试'})
        self.assertEqual(code, 202)
        for _ in range(100):
            _, _, state = self.call(endpoint + '/' + data['id'])
            if state['status'] != 'running':
                break
            time.sleep(.01)
        self.assertEqual(state['status'], 'completed')
        self.assertEqual([r['name'] for r in state['entries']], ['面试.txt'])
        self.assertNotIn('cancel', state)
        self.assertEqual(self.call(endpoint, method='POST', body={'path': str(self.root), 'query': ''})[0], 400)
        self.assertEqual(self.call(endpoint, method='POST', body={'path': str(self.root), 'query': 'a'}, headers={'Origin': 'https://bad.example'})[0], 403)

    def test_concurrency_limit_is_independent_of_other_routes(self):
        for _ in range(3):
            self.server.files.download_slots.acquire()
        try:
            self.assertEqual(self.call(self.file_url('download'))[0], 429)
            self.assertEqual(self.call('/api/files/locations')[0], 200)
        finally:
            for _ in range(3):
                self.server.files.download_slots.release()


class FileServiceTests(unittest.TestCase):
    def test_windows_path_forms_are_unambiguous(self):
        self.assertEqual(normalize_windows('F:/求职/简历.pdf'), 'F:\\求职\\简历.pdf')
        for value in ['F:relative', '\\\\server\\share', '\\\\?\\C:\\file', 'C:\\a:secret',
                      'C:\\a\\..\\b', 'C:\\a\\.\\b', 'C:\\NUL.txt', 'C:\\a.\\b', 'C:\\a\x00']:
            with self.subTest(value=value), self.assertRaises(FileError):
                normalize_windows(value)

    def test_large_download_memory_is_bounded_and_disconnect_releases_slot(self):
        class Sink:
            def __init__(self, fail=False):
                self.total = self.maximum = 0
                self.fail = fail
            def write(self, chunk):
                self.total += len(chunk)
                self.maximum = max(self.maximum, len(chunk))
                if self.fail:
                    raise BrokenPipeError()
        class Handler:
            command = 'GET'
            headers = {}
            close_connection = False
            def send_response(self, code): self.code = code
            def send_header(self, *args): pass
            def end_headers(self): pass
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            path = root / 'sparse.bin'
            with path.open('wb') as file:
                file.truncate(64 * 1024 * 1024)
            library = FileBrowser(root, volumes=[root])
            handler = Handler()
            handler.wfile = Sink()
            tracemalloc.start()
            try:
                download(handler, library, str(path))
                _, peak = tracemalloc.get_traced_memory()
            finally:
                tracemalloc.stop()
            self.assertEqual(handler.wfile.total, path.stat().st_size)
            self.assertLessEqual(handler.wfile.maximum, CHUNK_SIZE)
            self.assertLess(peak, 2 * 1024 * 1024)
            handler.wfile = Sink(fail=True)
            download(handler, library, str(path))
            self.assertTrue(handler.close_connection)
            for _ in range(3): self.assertTrue(library.download_slots.acquire(blocking=False))
            for _ in range(3): library.download_slots.release()
            events = [json.loads(line) for line in (root / 'file-downloads.jsonl').read_text().splitlines()]
            self.assertEqual([event['outcome'] for event in events], ['sent', 'interrupted'])
            library.close()

    def test_pagination_and_cancelled_search(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for n in range(110): (root / f'note-{n:03}.txt').touch()
            library = FileBrowser(root, volumes=[root])
            first, second = library.listing(str(root)), library.listing(str(root), 100)
            self.assertEqual((len(first['entries']), len(second['entries'])), (100, 10))
            self.assertEqual(first['next_offset'], 100)
            self.assertIsNone(second['next_offset'])
            original = library.entry
            def slow(path):
                time.sleep(.005)
                return original(path)
            with patch.object(library, 'entry', side_effect=slow):
                job = library.start_search(str(root), 'note')
                library.cancel_search(job['id'])
                library.close()
            self.assertEqual(library.search_state(job['id'])['status'], 'cancelled')


if __name__ == '__main__':
    unittest.main()
