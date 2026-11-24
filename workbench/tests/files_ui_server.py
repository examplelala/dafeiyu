"""Browser fixture with temporary documents and database; no production services."""
import json
from pathlib import Path
import sys
import tempfile

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parents[2])]
from serve import Console
from app.file_browser import FileBrowser


with tempfile.TemporaryDirectory(prefix='dafeiyu-files-ui-') as temp:
    base = Path(temp)
    docs = base / 'documents'
    docs.mkdir()
    nested = docs / '求职材料'
    nested.mkdir()
    name = '中文 简历 & [终稿].txt'
    (nested / name).write_text('原文件下载测试\n<script>window.fileInjected=1</script>', encoding='utf-8')
    (docs / '.env').write_text('fixture-private', encoding='utf-8')
    for n in range(105):
        (docs / f'材料-{n:03}.txt').write_text('fixture', encoding='utf-8')
    server = Console(('127.0.0.1', 0), base / 'fixture.sqlite3', allow_local=True)
    server.files.close()
    server.files = FileBrowser(base, volumes=[docs], shortcuts=[('测试资料', docs)])
    print(json.dumps({'port': server.server_port, 'root': str(docs), 'nested': str(nested), 'name': name}, ensure_ascii=False), flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()
