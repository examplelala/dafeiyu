"""Opt-in real PowerPoint smoke test, always with an isolated DB and copied fixture.

E:\Python3.10\python.exe workbench\tests\slide_preview_windows.py --fixture <test.pptx>
"""
import argparse
import hashlib
import http.client
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import time
from unittest.mock import patch
from urllib.parse import urlencode

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parents[2])]
from serve import Console
from app.file_browser import FileBrowser
from app.slide_preview import convert


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--fixture', type=Path, required=True)
    args = parser.parse_args()
    if os.name != 'nt':
        parser.error('Run this opt-in test on Windows with PowerPoint installed')
    with tempfile.TemporaryDirectory(prefix='dafeiyu-real-slide-test-') as temporary:
        base = Path(temporary)
        docs = base / 'documents'
        docs.mkdir()
        source = docs / 'layout.pptx'
        shutil.copyfile(args.fixture, source)
        original = hashlib.sha256(source.read_bytes()).hexdigest()
        server = Console(('127.0.0.1', 0), base / 'fixture.sqlite3', allow_local=True)
        server.files.close()
        server.files = FileBrowser(base, volumes=[docs])
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        def get(route, headers=None):
            conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=10)
            try:
                conn.request('GET', '/api/files/' + route + '?' + urlencode({'path': str(source)}), headers=headers or {})
                result = conn.getresponse()
                return result.status, dict(result.getheaders()), result.read()
            finally:
                conn.close()
        try:
            started = time.monotonic()
            while True:
                code, _, body = get('preview')
                assert code == 200, code
                data = json.loads(body)
                if data['rendition']['status'] not in ('queued', 'running', 'busy'):
                    break
                assert time.monotonic() - started < 110, 'native conversion timed out'
                time.sleep(.25)
            assert data['preview'] == 'slides' and data['rendition']['status'] == 'ready', data.get('note')
            elapsed = round(time.monotonic() - started, 2)
            code, headers, body = get('slides/content', {'Range': 'bytes=0-7'})
            assert code == 206 and body.startswith(b'%PDF-'), (code, body[:8])
            assert headers['Content-Type'] == 'application/pdf'
            target = next(server.files.slides.root.glob('*.pdf'))
            modified = target.stat().st_mtime_ns
            for _ in range(3):
                assert json.loads(get('preview')[2])['rendition']['status'] == 'ready'
            assert target.stat().st_mtime_ns == modified
            assert hashlib.sha256(source.read_bytes()).hexdigest() == original
            assert get('download')[2] == source.read_bytes()
            # Exercise the native watchdog without opening Office or touching user documents.
            sleeper = base / 'sleep.ps1'
            sleeper.write_text('param($Source,$Destination,$OwnerFile)\nStart-Sleep -Seconds 30\n', encoding='utf-8')
            for cancelled in (False, True):
                closing = threading.Event()
                if cancelled:
                    closing.set()
                start = time.monotonic()
                with patch('app.slide_preview.WORKER', sleeper):
                    try:
                        convert(source, base / 'timeout.pdf', closing, .1)
                    except RuntimeError:
                        pass
                    else:
                        raise AssertionError('watchdog did not stop the helper')
                assert time.monotonic() - start < 10
            print(json.dumps({'realPowerPoint': True, 'conversionSeconds': elapsed,
                              'httpRange': True, 'cacheReused': True, 'sourceUnchanged': True,
                              'watchdogTimeoutAndCancel': True, 'isolatedDatabase': True}))
        finally:
            server.shutdown()
            server.server_close()
            thread.join(3)


if __name__ == '__main__':
    main()
