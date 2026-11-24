"""Local browser fixture; all state and credentials live in a temporary directory."""
import json
from pathlib import Path
import sys
import tempfile

sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parents[2])]
from serve import Console


with tempfile.TemporaryDirectory(prefix='dafeiyu-input-ui-') as folder:
    root=Path(folder)
    one=root/'knowledge.md';one.write_text('# 知识库\n参考资料，不是新决定。',encoding='utf-8')
    two=root/'temporary.md';two.write_text('临时材料 <script>window.inputInjected=1</script>',encoding='utf-8')
    server=Console(('127.0.0.1',0),root/'fixture.sqlite3',allow_local=True)
    server.repository.seed_scan_schedule()
    with server.store.connect() as db, db:
        for identity,mode,status,stamp in [('check-done','APPLY','completed','2026-11-20T09:00:00+08:00'),('check-preview','PREVIEW','failed','2026-11-20T10:00:00+08:00')]:
            db.execute("INSERT INTO runs(id,mode,status,started_at,finished_at,settings,sources,result,error) VALUES(?,?,?,?,?,'{}','{}','{}','')",(identity,mode,status,stamp,stamp))
    server.application.inputs.save_source({'spec':{'name':'项目知识库','connector':'local.files','parser':'memory','purpose':'reference','selection':{'mode':'current'}},'binding':{'path':str(one)}})
    print(json.dumps({'port':server.server_port,'one':str(one),'two':str(two)}),flush=True)
    try: server.serve_forever()
    finally: server.server_close()
