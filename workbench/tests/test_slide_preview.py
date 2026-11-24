"""Conversion lifecycle, source policy and HTTP Range coverage using isolated data."""
import http.client
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from urllib.parse import urlencode

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parents[2])]
from app.file_browser import FileBrowser, FileError
from app.file_preview import preview
from app.slide_preview import SlidePreviews
from file_preview_fixtures import create, pdf_bytes
from serve import Console


class SlidePreviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='dafeiyu-slides-test-')
        self.base = Path(self.temp.name)
        self.docs = self.base / 'documents'
        create(self.docs)
        self.library = FileBrowser(self.base, volumes=[self.docs])
        self.source = self.docs / '答辩.pptx'
        self.calls = []
        self.started, self.finish = threading.Event(), threading.Event()
        self.finish.set()
        self.library.slides.converter = self.converter

    def tearDown(self):
        self.finish.set()
        self.library.close()
        self.temp.cleanup()

    def converter(self, source, output, closing, timeout):
        self.calls.append(source.read_bytes())
        self.started.set()
        while not self.finish.wait(.01):
            if closing.is_set():
                raise RuntimeError('cancelled')
        output.write_bytes(pdf_bytes())

    def settled(self, source=None):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            state = self.library.slides.request(str(source or self.source))
            if state['status'] not in ('queued', 'running', 'busy'):
                return state
            time.sleep(.01)
        self.fail('Conversion did not settle')

    def test_background_deduplication_cache_and_source_invalidation(self):
        original = self.source.read_bytes()
        self.finish.clear()
        self.assertIn(self.library.slides.request(str(self.source))['status'], ('queued', 'running'))
        self.assertTrue(self.started.wait(2))
        for _ in range(5):
            self.assertEqual(self.library.slides.request(str(self.source))['status'], 'running')
        self.assertEqual(len(self.calls), 1)
        self.finish.set()
        self.assertEqual(self.settled()['status'], 'ready')
        self.assertEqual(self.source.read_bytes(), original)
        self.assertEqual(self.calls[0], original)
        self.assertEqual(self.settled()['status'], 'ready')
        self.assertEqual(len(self.calls), 1)
        # A fresh service reuses disk cache without executing the converter.
        other = SlidePreviews(self.library, converter=lambda *args: self.fail('cache missed'))
        self.assertEqual(other.request(str(self.source))['status'], 'ready')
        other.close()
        self.source.write_bytes(original + b'changed')
        with self.assertRaises(FileError) as error:
            self.library.slides.open_pdf(str(self.source))
        self.assertEqual(error.exception.status, 409)
        self.assertEqual(self.settled()['status'], 'ready')
        self.assertEqual(len(self.calls), 2)

    def test_cache_never_bypasses_original_file_access(self):
        self.assertEqual(self.settled()['status'], 'ready')
        target = next(self.library.slides.root.glob('*.pdf'))
        with self.assertRaises(FileError) as error:
            self.library.resolve(str(target), directory=False)
        self.assertEqual(error.exception.status, 403)
        with self.assertRaises(FileError):
            self.library.slides.open_pdf(str(self.docs / '.env'))
        self.source.unlink()
        with self.assertRaises(FileNotFoundError):
            self.library.slides.open_pdf(str(self.source))

    def test_converter_failure_falls_back_to_text_and_does_not_retry_on_each_poll(self):
        def fail(*args):
            self.calls.append('failure')
            raise RuntimeError('native details must not be exposed')
        self.library.slides.converter = fail
        self.assertEqual(self.settled()['status'], 'failed')
        data = preview(self.library, str(self.source))
        self.assertEqual(data['preview'], 'office')
        self.assertIn('实际第一页', data['text'])
        self.assertIn('文字预览', data['note'])
        self.assertNotIn('native details', str(data))
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(list(self.library.slides.root.glob('*.pdf')), [])
        self.assertEqual(list(self.library.slides.root.glob('job-*')), [])

    def test_invalid_output_is_not_published_and_missing_cache_is_regenerated(self):
        self.library.slides.converter = lambda source, output, *args: output.write_bytes(b'not a pdf at all')
        self.assertEqual(self.settled()['status'], 'failed')
        self.assertEqual(list(self.library.slides.root.glob('*.pdf')), [])
        self.library.slides.jobs.clear()
        self.library.slides.converter = self.converter
        self.assertEqual(self.settled()['status'], 'ready')
        next(self.library.slides.root.glob('*.pdf')).unlink()
        self.assertEqual(self.settled()['status'], 'ready')
        self.assertEqual(len(self.calls), 2)

    def test_close_cancels_conversion_and_removes_partial_files(self):
        self.finish.clear()
        self.library.slides.request(str(self.source))
        self.assertTrue(self.started.wait(2))
        self.library.slides.close()
        self.assertEqual(list(self.library.slides.root.glob('*')), [])
        with self.assertRaises(FileError) as error:
            self.library.slides.request(str(self.source))
        self.assertEqual(error.exception.status, 503)

    def test_queue_is_bounded_and_only_one_converter_runs(self):
        self.finish.clear()
        self.library.slides.request(str(self.source))
        self.assertTrue(self.started.wait(2))
        for index in range(1, 4):
            another = self.docs / f'copy-{index}.pptx'
            another.write_bytes(self.source.read_bytes())
            state = self.library.slides.request(str(another))
            self.assertEqual(state['status'], 'queued' if index < 3 else 'busy')
        self.assertEqual(len(self.calls), 1)
        self.finish.set()
        self.assertEqual(self.settled()['status'], 'ready')


class SlidePreviewHTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix='dafeiyu-slides-http-')
        cls.base = Path(cls.temp.name)
        cls.docs = cls.base / 'documents'
        create(cls.docs)
        cls.source = cls.docs / '答辩.pptx'
        cls.server = Console(('127.0.0.1', 0), cls.base / 'fixture.sqlite3', remote_password='preview-test-only')
        cls.server.files.close()
        cls.server.files = FileBrowser(cls.base, volumes=[cls.docs])
        cls.server.files.slides.converter = lambda source, output, *args: output.write_bytes(pdf_bytes())
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        deadline = time.monotonic() + 5
        while cls.server.files.slides.request(str(cls.source))['status'] != 'ready':
            if time.monotonic() > deadline:
                raise AssertionError('fixture conversion failed')
            time.sleep(.01)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(3)
        cls.temp.cleanup()

    def get(self, route='slides/content', *, path=None, login=True, headers=None, method='GET'):
        conn = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=5)
        values = {'Cookie': 'reminder_session=' + self.server.session} if login else {}
        values.update(headers or {})
        try:
            conn.request(method, '/api/files/' + route + '?' + urlencode({'path': str(path or self.source)}), headers=values)
            response = conn.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            conn.close()

    def test_rendition_auth_range_head_and_original_download(self):
        self.assertEqual(self.get(login=False)[0], 401)
        code, headers, body = self.get(headers={'Range': 'bytes=0-7', 'Accept-Encoding': 'gzip'})
        self.assertEqual(code, 206)
        self.assertEqual(body, b'%PDF-1.4')
        self.assertEqual(headers['Content-Type'], 'application/pdf')
        self.assertNotIn('Content-Encoding', headers)
        self.assertTrue(headers['Content-Range'].startswith('bytes 0-7/'))
        self.assertEqual(self.get(headers={'Range': 'bytes=999999999-'})[0], 416)
        code, headers, body = self.get(method='HEAD')
        self.assertEqual(code, 200)
        self.assertEqual(body, b'')
        self.assertEqual(int(headers['Content-Length']), len(pdf_bytes()))
        self.assertEqual(self.get('download')[2], self.source.read_bytes())
        data = json.loads(self.get('preview')[2])
        self.assertEqual(data['preview'], 'slides')
        self.assertEqual(data['rendition']['status'], 'ready')

    def test_rendition_endpoint_still_rejects_private_and_wrong_file_types(self):
        self.assertEqual(self.get(path=self.docs / '.env')[0], 403)
        self.assertEqual(self.get(path=self.docs / '报告.pdf')[0], 415)
        target = next(self.server.files.slides.root.glob('*.pdf'))
        self.assertEqual(self.get('content', path=target)[0], 403)


if __name__ == '__main__':
    unittest.main()
