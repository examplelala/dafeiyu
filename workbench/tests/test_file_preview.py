"""Preview cannot execute file content, escape file policy or read unbounded data."""
import http.client
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from urllib.parse import urlencode

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parents[2])]
from serve import Console
from app.file_browser import FileBrowser
from app.file_preview import TEXT_BYTES, TEXT_CHARS
from file_preview_fixtures import create, zip_document


class PreviewHTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix='dafeiyu-preview-test-')
        cls.base = Path(cls.temp.name)
        cls.root = cls.base / 'documents'
        create(cls.root)
        cls.server = Console(('127.0.0.1', 0), cls.base / 'fixture.sqlite3', remote_password='preview-fixture-password')
        cls.server.files.close()
        cls.server.files = FileBrowser(cls.base, volumes=[cls.root])
        cls.server.files.slides.converter = None  # Deterministic text-fallback coverage on every host.
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(3)
        cls.temp.cleanup()

    def get(self, route, name=None, headers=None, login=True):
        if name:
            route = '/api/files/' + route + '?' + urlencode({'path': str(self.root / name)})
        conn = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)
        values = {'Cookie': 'reminder_session=' + self.server.session} if login else {}
        values.update(headers or {})
        try:
            conn.request('GET', route, headers=values)
            response = conn.getresponse()
            data = response.read()
            if response.getheader('Content-Type', '').startswith('application/json'):
                data = json.loads(data)
            return response.status, dict(response.getheaders()), data
        finally:
            conn.close()

    def test_file_types_and_download_still_independent(self):
        code, _, data = self.get('list', '.')
        self.assertEqual(code, 200)
        rows = {item['name']: item for item in data['entries']}
        self.assertEqual(rows['报告.pdf']['kind'], 'pdf')
        self.assertEqual(rows['简历.docx']['kind'], 'word')
        self.assertEqual(rows['答辩.pptx']['kind'], 'slides')
        self.assertEqual(rows['结果.xlsx']['kind'], 'sheet')
        self.assertIsNone(rows['旧文档.doc']['preview'])
        self.assertEqual(self.get('download', '简历.docx')[2], (self.root / '简历.docx').read_bytes())

    def test_login_and_protected_paths_apply_to_all_preview_routes(self):
        for route in ('preview', 'content'):
            self.assertEqual(self.get(route, '报告.pdf', login=False)[0], 401)
            self.assertEqual(self.get(route, '.env')[0], 403)
        self.assertEqual(self.get('/file-pdf', login=False)[0], 303)
        self.assertEqual(self.get('/vendor/pdfjs-6.5.438/pdf.min.mjs', login=False)[0], 303)

    def test_raw_content_is_allowlisted_and_range_streamed(self):
        for name in ('网页.html', '矢量图.svg', '笔记.md', '简历.docx'):
            self.assertEqual(self.get('content', name)[0], 415)
        code, headers, data = self.get('content', '报告.pdf', headers={'Range': 'bytes=0-7', 'Accept-Encoding': 'gzip'})
        self.assertEqual(code, 206)
        self.assertEqual(data, b'%PDF-1.4')
        self.assertEqual(headers['Content-Type'], 'application/pdf')
        self.assertTrue(headers['Content-Disposition'].startswith('inline;'))
        self.assertNotIn('Content-Encoding', headers)
        self.assertIn('sandbox', headers['Content-Security-Policy'])
        self.assertEqual(self.get('content', '示意图.png')[1]['Content-Type'], 'image/png')

    def test_text_is_plain_text_and_truncation_preserves_utf8(self):
        code, _, data = self.get('preview', '笔记.md')
        self.assertEqual(code, 200)
        self.assertIn('<script>', data['text'])
        self.assertFalse(data['truncated'])
        path = self.root / 'large.txt'
        path.write_bytes('中文测试'.encode() * (TEXT_BYTES // 12 + 10))
        code, _, data = self.get('preview', path.name)
        self.assertEqual(code, 200)
        self.assertTrue(data['truncated'])
        self.assertEqual(data['encoding'], 'utf-8-sig')
        self.assertLessEqual(len(data['text']), TEXT_CHARS)
        self.assertEqual(data['text'][:4], '中文测试')

    def test_word_slides_and_sheets_are_local_text_previews(self):
        code, _, word = self.get('preview', '简历.docx')
        self.assertEqual(code, 200)
        self.assertIn('简历正文\t技术经历', word['text'])
        self.assertIn('<script>', word['text'])
        code, _, slides = self.get('preview', '答辩.pptx')
        self.assertEqual(code, 200)
        self.assertLess(slides['text'].index('实际第一页'), slides['text'].index('实际第二页'))
        code, _, sheet = self.get('preview', '结果.xlsx')
        self.assertEqual(code, 200)
        self.assertIn('A1: 准确率', sheet['text'])
        self.assertIn('C1: 0.92', sheet['text'])

    def test_malformed_and_expanding_xml_do_not_execute_or_expand(self):
        (self.root / 'broken.docx').write_bytes(b'not zip')
        self.assertEqual(self.get('preview', 'broken.docx')[0], 415)
        zip_document(self.root / 'entity.docx', {'word/document.xml': '<!DOCTYPE doc [<!ENTITY a "payload">]><doc>&a;</doc>'})
        self.assertEqual(self.get('preview', 'entity.docx')[0], 415)
        zip_document(self.root / 'bomb.docx', {'word/document.xml': '<doc>' + 'a' * (1024 * 1024) + '</doc>'})
        self.assertEqual(self.get('preview', 'bomb.docx')[0], 413)

    def test_preview_size_caps_apply_even_to_direct_content_requests(self):
        for name, size in [('large.pdf', 101 * 1024 * 1024), ('large.png', 26 * 1024 * 1024), ('large.docx', 33 * 1024 * 1024)]:
            with (self.root / name).open('wb') as file:
                file.truncate(size)
            self.assertEqual(self.get('preview', name)[0], 413)
            if not name.endswith('.docx'):
                self.assertEqual(self.get('content', name)[0], 413)

    def test_pdf_viewer_policy_and_local_dependencies(self):
        code, headers, body = self.get('/file-pdf')
        self.assertEqual(code, 200)
        self.assertIn(b'/file-pdf.mjs?v=', body)
        self.assertIn("worker-src 'self'", headers['Content-Security-Policy'])
        self.assertNotIn('unsafe-eval', headers['Content-Security-Policy'])
        for route in ('/file-pdf.mjs', '/file-pdf.css', '/vendor/pdfjs-6.5.438/pdf.min.mjs',
                      '/vendor/pdfjs-6.5.438/pdf.worker.min.mjs', '/vendor/pdfjs-6.5.438/cmaps/UniGB-UCS2-H.bcmap'):
            self.assertEqual(self.get(route)[0], 200, route)
        self.assertEqual(self.get('/vendor/pdfjs-6.5.438/../file_preview.py')[0], 404)


if __name__ == '__main__':
    unittest.main()
