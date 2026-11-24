"""Inspection configuration, machine bindings and immutable run evidence."""
from __future__ import annotations

import json
import datetime as dt
import os
from pathlib import Path
import platform
import uuid

from ..settings import BASE, now, parse_time
from .contracts import CONNECTORS, InputError, digest, validate_spec, validate_binding


class InputRepository:
    def __init__(self, store):
        self.store = store
        # Moving/copying the checkout or changing OS/user invalidates local bindings.
        self.machine = digest([platform.node(), platform.system(), str(Path.home()), str(store.path.parent.resolve())])[:24]
        with store.connect() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS input_sources(id TEXT PRIMARY KEY,spec TEXT NOT NULL,
                  revision INTEGER NOT NULL,mandatory INTEGER NOT NULL DEFAULT 0,archived INTEGER NOT NULL DEFAULT 0,
                  created_at TEXT NOT NULL,updated_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS input_versions(source_id TEXT NOT NULL,revision INTEGER NOT NULL,
                  spec TEXT NOT NULL,created_at TEXT NOT NULL,PRIMARY KEY(source_id,revision));
                CREATE TABLE IF NOT EXISTS input_bindings(source_id TEXT NOT NULL,machine TEXT NOT NULL,
                  binding TEXT NOT NULL,updated_at TEXT NOT NULL,PRIMARY KEY(source_id,machine));
                CREATE TABLE IF NOT EXISTS input_connections(id TEXT NOT NULL,machine TEXT NOT NULL,
                  kind TEXT NOT NULL,name TEXT NOT NULL,config TEXT NOT NULL,updated_at TEXT NOT NULL,
                  PRIMARY KEY(id,machine));
                CREATE TABLE IF NOT EXISTS input_operations(id TEXT PRIMARY KEY,request_key TEXT UNIQUE NOT NULL,
                  fingerprint TEXT NOT NULL,kind TEXT NOT NULL,status TEXT NOT NULL,
                  result TEXT,error TEXT,created_at TEXT NOT NULL,finished_at TEXT);
                CREATE TABLE IF NOT EXISTS input_bundles(run_id TEXT PRIMARY KEY,payload TEXT NOT NULL,created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS input_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
            ''')
        self._seed()

    def _seed(self):
        with self.store.connect() as db:
            if db.execute("SELECT 1 FROM input_meta WHERE key='initialized'").fetchone():
                return
        defaults = []
        for collection, label, mandatory in [('items', '我的事项', True), ('reminders', '已安排提醒', True),
                ('progress', '用户进展', True), ('conversations', '大肥鱼对话', False),
                ('executions', 'AI 与查询任务结果', False), ('memory', '小鱼记忆', False)]:
            defaults.append(('internal-' + collection, dict(name=label, connector='dafeiyu.records',
                resource={'collection': collection}, purpose='reference' if mandatory or collection in ('memory','executions') else 'evidence',
                enabled=mandatory, selection={'mode': 'current'}), {}, mandatory))
        production = self.store.path.resolve() == (BASE / 'reminder.sqlite3').resolve()
        if production:
            from chat_history.sources import discover
            for native in discover(self.store.path.parent):
                if native.path.exists():
                    defaults.append(('history-' + native.id[:24], dict(name=native.label + ' · ' + native.environment,
                        connector='local.files', parser=native.kind, resource={}, purpose='evidence',
                        selection={'mode': 'window', 'lookback_hours': self.store.settings()['lookback_hours']}),
                        {'path': str(native.path)}, False))
            import feishu
            for connector, label, resource in [('feishu.sheets', '招聘记录', {'spreadsheet_token': feishu.SPREADSHEET, 'sheet_id': feishu.SHEET, 'key_columns':'序号'}),
                    ('feishu.tasks', '飞书任务', {}), ('feishu.calendar', '飞书日历', {'calendar_id': feishu.CALENDAR_ID, 'horizon_hours':72})]:
                selection={'mode':'current'}
                if connector=='feishu.sheets':
                    selection['filters']=[{'field':'当前状态','op':'in','value':sorted(feishu.ACTIVE)}]
                defaults.append((connector.replace('.', '-'), dict(name=label, connector=connector, resource=resource,
                    selection=selection, purpose='evidence'), {'connection_id': 'feishu-default'}, False))
            for account, label in [('primary', '主邮箱'), ('secondary', '备用邮箱')]:
                days = self.store.settings()['mail_lookback_days']
                defaults.append(('mail-' + account, dict(name=label, connector='mail.imap', resource={'mailbox':'INBOX'},
                    enabled=days > 0, selection={'mode':'window', 'lookback_hours': max(24, days * 24)}, purpose='evidence'),
                    {'connection_id':'mail-' + account}, False))
        stamp = now()
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute("SELECT 1 FROM input_meta WHERE key='initialized'").fetchone():
                return
            if production:
                connections = [('feishu-default', 'feishu', '当前飞书连接', {'transport':'lark'}),
                               ('search-default', 'search', '当前网页搜索', {})]
                connections += [('mail-' + a, 'imap', l, {'host':'imap.163.com', 'port':993,
                    'transport':'wsl' if os.name == 'nt' else 'local', 'credential_provider':'netease-existing', 'account':a})
                    for a,l in [('primary','网易主邮箱'),('secondary','网易备用邮箱')]]
                for identity, kind, label, config in connections:
                    db.execute('INSERT INTO input_connections VALUES(?,?,?,?,?,?)', (identity,self.machine,kind,label,json.dumps(config),stamp))
            for identity, spec, binding, mandatory in defaults:
                normalized = validate_spec(spec)
                encoded = json.dumps(normalized, ensure_ascii=False)
                db.execute('INSERT INTO input_sources VALUES(?,?,1,?,0,?,?)',(identity,encoded,int(mandatory),stamp,stamp))
                db.execute('INSERT INTO input_versions VALUES(?,1,?,?)',(identity,encoded,stamp))
                db.execute('INSERT INTO input_bindings VALUES(?,?,?,?)',(identity,self.machine,json.dumps(binding),stamp))
            db.execute("INSERT INTO input_meta VALUES('initialized','1')")

    def _decode(self, row, binding):
        value = dict(row)
        value['spec'] = json.loads(value['spec'])
        value['mandatory'] = bool(value['mandatory'])
        value['category'] = CONNECTORS[value['spec']['connector']]['category']
        value['binding'] = json.loads(binding) if binding else None
        spec = value['spec']
        life = spec['lifecycle']
        state = 'ready'
        if life.get('until') and parse_time(life['until']) <= parse_time(now()): state = 'expired'
        elif life.get('from') and parse_time(life['from']) > parse_time(now()): state = 'not_started'
        elif not spec['enabled']: state = 'disabled'
        elif value['category'] != 'internal' and value['binding'] is None: state = 'unbound'
        elif spec['connector']=='local.files' and not (value['binding'] or {}).get('path'): state = 'unbound'
        elif CONNECTORS[spec['connector']]['connection'] and not (value['binding'] or {}).get('connection_id'): state = 'unbound'
        elif value['binding'] and value['binding'].get('connection_id') and not self.connection(value['binding']['connection_id']): state = 'unbound'
        value['state'] = state
        return value

    def list(self):
        with self.store.connect() as db:
            rows = db.execute('SELECT s.*,b.binding FROM input_sources s LEFT JOIN input_bindings b '
                'ON b.source_id=s.id AND b.machine=? WHERE s.archived=0 ORDER BY s.created_at,s.id',(self.machine,)).fetchall()
        return [self._decode({k:r[k] for k in r.keys() if k != 'binding'}, r['binding']) for r in rows]

    def get(self, identity):
        return next((s for s in self.list() if s['id'] == identity), None)

    def save(self, spec, binding=None, identity=None, expected_revision=None, request_key=None):
        spec = validate_spec(spec)
        if request_key is not None and (not isinstance(request_key,str) or not 1<=len(request_key)<=200):
            raise InputError('请求编号应为 1–200 字符')
        fingerprint = digest(['source.save',identity,spec,binding,expected_revision])
        if request_key:
            with self.store.connect() as db:
                previous=db.execute('SELECT fingerprint,result FROM input_operations WHERE request_key=?',(request_key,)).fetchone()
            if previous:
                if previous['fingerprint'] != fingerprint: raise InputError('同一请求编号对应不同内容','REQUEST_CONFLICT',409)
                return json.loads(previous['result'])
        old = self.get(identity) if identity else None
        if identity and not old: raise InputError('来源不存在', 'NOT_FOUND', 404)
        if old and expected_revision != old['revision']: raise InputError('来源已更新，请刷新后重试', 'REVISION_CONFLICT', 409)
        if old and old['mandatory'] and spec != old['spec']:
            raise InputError('必需的内部状态由系统管理', 'MANDATORY_SOURCE', 409)
        if binding is not None:
            binding = validate_binding(binding, spec)
            cid = binding.get('connection_id')
            conn = self.connection(cid) if cid else None
            if cid and (not conn or conn['kind'] != CONNECTORS[spec['connector']]['connection']):
                raise InputError('连接类型与来源不匹配')
        identity, stamp = identity or uuid.uuid4().hex, now()
        revision = old['revision'] + 1 if old else 1
        encoded = json.dumps(spec, ensure_ascii=False)
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if request_key:
                previous=db.execute('SELECT fingerprint,result FROM input_operations WHERE request_key=?',(request_key,)).fetchone()
                if previous:
                    if previous['fingerprint'] != fingerprint: raise InputError('同一请求编号对应不同内容','REQUEST_CONFLICT',409)
                    return json.loads(previous['result'])
            if old:
                changed = db.execute('UPDATE input_sources SET spec=?,revision=?,updated_at=? WHERE id=? AND revision=?',
                    (encoded,revision,stamp,identity,expected_revision)).rowcount
                if not changed: raise InputError('来源配置冲突', 'REVISION_CONFLICT', 409)
            else:
                db.execute('INSERT INTO input_sources VALUES(?,?,?,0,0,?,?)',(identity,encoded,revision,stamp,stamp))
            db.execute('INSERT INTO input_versions VALUES(?,?,?,?)',(identity,revision,encoded,stamp))
            if old and old['spec']['connector'] != spec['connector']:
                db.execute('DELETE FROM input_bindings WHERE source_id=?',(identity,))
            if binding is not None:
                db.execute('INSERT INTO input_bindings VALUES(?,?,?,?) ON CONFLICT(source_id,machine) DO UPDATE SET binding=excluded.binding,updated_at=excluded.updated_at',
                    (identity,self.machine,json.dumps(binding),stamp))
            if request_key:
                current=db.execute('SELECT s.*,b.binding FROM input_sources s LEFT JOIN input_bindings b ON b.source_id=s.id AND b.machine=? WHERE s.id=?',(self.machine,identity)).fetchone()
                result=self._decode({k:current[k] for k in current.keys() if k!='binding'},current['binding'])
                db.execute("INSERT INTO input_operations VALUES(?,?,?,'source.save','succeeded',?,NULL,?,?)",
                    (uuid.uuid4().hex,request_key,fingerprint,json.dumps(result,ensure_ascii=False),stamp,stamp))
        return self.get(identity)

    def archive(self, identity, revision):
        with self.store.connect() as db:
            row = db.execute('SELECT revision,mandatory FROM input_sources WHERE id=? AND archived=0',(identity,)).fetchone()
            if not row: raise InputError('来源不存在','NOT_FOUND',404)
            if row['mandatory']: raise InputError('必需的内部状态不能移除','MANDATORY_SOURCE',409)
            if row['revision'] != revision: raise InputError('来源已更新','REVISION_CONFLICT',409)
            db.execute('UPDATE input_sources SET archived=1,updated_at=? WHERE id=?',(now(),identity))
        return {'archived':True}

    def connections(self):
        with self.store.connect() as db:
            return [dict(r,config=json.loads(r['config'])) for r in db.execute('SELECT id,kind,name,config FROM input_connections WHERE machine=? ORDER BY name',(self.machine,))]

    def connection(self, identity):
        return next((c for c in self.connections() if c['id'] == identity), None)

    def save_connection(self, identity, kind, name, config):
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            previous=db.execute('SELECT 1 FROM input_connections WHERE id=? AND machine=?',(identity,self.machine)).fetchone()
            db.execute('INSERT INTO input_connections VALUES(?,?,?,?,?,?) ON CONFLICT(id,machine) DO UPDATE SET '
                'kind=excluded.kind,name=excluded.name,config=excluded.config,updated_at=excluded.updated_at',
                (identity,self.machine,kind,name,json.dumps(config),now()))
            if previous:
                # A new account/authorization invalidates receipts and source snapshots.
                affected=[r['source_id'] for r in db.execute('SELECT source_id,binding FROM input_bindings WHERE machine=?',(self.machine,))
                          if json.loads(r['binding']).get('connection_id')==identity]
                for source_id in affected:
                    row=db.execute('SELECT spec,revision FROM input_sources WHERE id=?',(source_id,)).fetchone()
                    revision=row['revision']+1
                    db.execute('UPDATE input_sources SET revision=?,updated_at=? WHERE id=?',(revision,now(),source_id))
                    db.execute('INSERT INTO input_versions VALUES(?,?,?,?)',(source_id,revision,row['spec'],now()))
        return self.connection(identity)

    def begin_operation(self, key, kind, args):
        fingerprint = digest([kind,args])
        if not isinstance(key, str) or not 1 <= len(key) <= 200: raise InputError('请提供请求编号')
        identity = uuid.uuid4().hex
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            old = db.execute('SELECT * FROM input_operations WHERE request_key=?',(key,)).fetchone()
            if old:
                if old['fingerprint'] != fingerprint: raise InputError('同一请求编号不能用于不同操作','REQUEST_CONFLICT',409)
                return old['id'], False
            db.execute("INSERT INTO input_operations VALUES(?,?,?,?,'pending',NULL,NULL,?,NULL)",(identity,key,fingerprint,kind,now()))
        return identity, True

    def finish_operation(self, identity, result=None, error=None, running=False):
        with self.store.connect() as db:
            db.execute("UPDATE input_operations SET status=?,result=?,error=?,finished_at=? WHERE id=? AND status IN ('pending','running')",
                ('running' if running else 'failed' if error else 'succeeded', json.dumps(result,ensure_ascii=False),
                 str(error)[:500] if error else None, None if running else now(),identity))

    def operation(self, identity):
        with self.store.connect() as db:
            r = db.execute('SELECT id,kind,status,result,error,created_at,finished_at FROM input_operations WHERE id=?',(identity,)).fetchone()
        if r is None: raise InputError('操作不存在','NOT_FOUND',404)
        if r['status'] in ('pending','running') and parse_time(now())-parse_time(r['created_at'])>dt.timedelta(minutes=3):
            self.finish_operation(identity,error='上轮读取已中断或超时，请重新预览。')
            return self.operation(identity)
        return dict(r,result=json.loads(r['result']) if r['result'] else None)

    def save_bundle(self, run_id, bundle):
        with self.store.connect() as db:
            db.execute('INSERT INTO input_bundles VALUES(?,?,?) ON CONFLICT(run_id) DO UPDATE SET payload=excluded.payload',
                (run_id,json.dumps(bundle,ensure_ascii=False),now()))

    def bundle(self, run_id):
        with self.store.connect() as db:
            r = db.execute('SELECT payload FROM input_bundles WHERE run_id=?',(run_id,)).fetchone()
        return json.loads(r[0]) if r else None
