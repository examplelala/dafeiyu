"""Preview fixture: generated files, isolated database, no model/Office processes."""
import json
import shutil
from pathlib import Path
import sys
import tempfile

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parents[2])]
from serve import Console
from app.file_browser import FileBrowser
from file_preview_fixtures import create, pdf_bytes

with tempfile.TemporaryDirectory(prefix='dafeiyu-preview-ui-') as temp:
    base = Path(temp)
    docs = base / 'documents'
    create(docs)
    # An ordinary real PNG also checks the inline image endpoint in the browser.
    (docs / '示意图.png').write_bytes((Path(__file__).resolve().parents[1] / 'static' / 'brand.png').read_bytes())
    server = Console(('127.0.0.1', 0), base / 'fixture.sqlite3', allow_local=True)
    server.files.close()
    server.files = FileBrowser(base, volumes=[docs], shortcuts=[('测试资料', docs)])
    validation = Path(__file__).resolve().parents[2] / 'output' / 'slide-preview-validation'
    layout = docs / '版式.pptx'
    if (validation / 'layout-fixture.pptx').exists():
        shutil.copyfile(validation / 'layout-fixture.pptx', layout)
    else:
        layout.write_bytes((docs / '答辩.pptx').read_bytes() + b'layout')
    pending = docs / '准备中.pptx'
    pending.write_bytes(layout.read_bytes() + b'pending')
    def converter(source, output, closing, timeout):
        content = source.read_bytes()
        if content == pending.read_bytes():
            closing.wait(2)
        elif content != layout.read_bytes():
            raise RuntimeError('Text fallback fixture')
        real_pdf = validation / 'layout-fixture.pdf'
        output.write_bytes(real_pdf.read_bytes() if real_pdf.exists() else pdf_bytes(4))
    server.files.slides.converter = converter
    print(json.dumps({'port': server.server_port}), flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()
