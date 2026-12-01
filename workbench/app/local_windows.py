"""Durable independent web windows; cc-connect owns execution and context."""
from __future__ import annotations
import base64
import datetime as dt
import hashlib
import json
import logging
from pathlib import Path
import re
import threading
import time
import uuid
from .agent_bridge import AgentBridge, BridgeUnavailable
from .reply_footer import antigravity_context_remaining, claude_context_remaining, lines as reply_footer_lines

LOG = logging.getLogger(__name__)
ACTIVE = ('sending', 'accepted', 'running', 'waiting', 'unknown', 'stopping')
ID = re.compile(r'[a-f0-9]{32}')
DEFAULT_TITLE = re.compile(r'(?:新窗口|本地窗口\s*\d+)')
AUTO_TITLE_LIMIT = 40
def now():
    from reminder_core.settings import now as stamp
    return stamp()
def encode(value): return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def turn_duration(turn):
    """Elapsed time for one turn, formatted like Feishu's ``用时 1m56s``."""
    try:
        start = dt.datetime.fromisoformat(str(turn.get('created_at') or ''))
        finished = turn.get('finished_at')
        if not finished:
            return ''
        seconds = int((dt.datetime.fromisoformat(str(finished)) - start).total_seconds())
    except (TypeError, ValueError):
        return ''
    if seconds < 0:
        return ''
    if seconds < 60:
        return '%ds' % seconds
    return '%dm%ds' % (seconds // 60, seconds % 60)


def progress_content(text):
    """Decode cc-connect's native progress payload, with old-text compatibility."""
    if not isinstance(text, str): return None
    prefix = '__cc_connect_progress_card_v1__:'
    if text.startswith(prefix):
        try: value = json.loads(text[len(prefix):])
        except (ValueError, TypeError): return {'items': [], 'truncated': True}
        if not isinstance(value, dict): return {'items': [], 'truncated': True}
        items = value.get('items')
        if not isinstance(items, list):
            entries=value.get('entries')
            items = [{'kind': 'info', 'text': v} for v in (entries if isinstance(entries,list) else []) if isinstance(v, str)]
        # Execution records are tools and public progress, not model reasoning.
        # `total` keeps Feishu's raw count so both surfaces show the same number,
        # while `items` stays filtered for the expanded list.
        raw = [v for v in items if isinstance(v, dict) and isinstance(v.get('text'), str)]
        clean = [v for v in raw if v.get('kind') in ('info', 'tool_use', 'tool_result', 'error')]
        return {'items': clean[-200:], 'truncated': bool(value.get('truncated')) or len(clean) > 200,
                'total': len(raw), 'hidden': len(raw) - len(clean)}
    if text.lstrip().startswith('⏳ **Progress**'):
        return {'items': [{'kind': 'info', 'text': text}], 'truncated': False}
    return None


class WindowConflict(ValueError): pass


class LocalWindows:
    def __init__(self, store, bridge_factory=AgentBridge, start=True, *, title_reader=None, title_generator=None, title_clock=time.monotonic):
        self.store = store
        path = store.path.parent/'input-secrets'/'local-windows'/'bridge.json'
        try: self.config = json.loads(path.read_text('utf-8-sig'))
        except (OSError, ValueError): self.config = {}
        self.enabled = self.config.get('enabled') is True
        self.assistants = {'daxiaojie': {'project': self.config.get('project', ''), 'name': '大小姐'}}
        for key, value in self.config.get('assistants', {}).items():
            if key == 'hakimi' and isinstance(value, dict) and value.get('enabled') is True and value.get('project'):
                self.assistants[key] = dict(value, name='哈基米')
        self.changed = threading.Condition(threading.RLock())
        self.mutation = threading.RLock()
        self.stopped = threading.Event()
        self.bridge = None
        self.thread = None
        self.titles = None
        if self.enabled:
            self._schema()
            from .local_window_titles import WindowTitles
            self.titles = WindowTitles(self, title_reader, title_generator, title_clock)
            self.bridge = bridge_factory(self.config, self.receive, self.connection_changed)
            if start:
                self.bridge.start()
                self.thread = threading.Thread(target=self._watch, daemon=True, name='local-window-reconcile')
                self.thread.start()

    def _schema(self):
        with self.store.connect() as db:
            db.executescript('''
              CREATE TABLE IF NOT EXISTS local_windows (
                id TEXT PRIMARY KEY,number INTEGER NOT NULL UNIQUE,title TEXT NOT NULL,
                session_key TEXT NOT NULL UNIQUE,session_id TEXT NOT NULL DEFAULT '',agent_session_id TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'creating',push_mode TEXT NOT NULL DEFAULT 'off',
                created_at TEXT NOT NULL,updated_at TEXT NOT NULL,last_pushed_at TEXT,archived INTEGER NOT NULL DEFAULT 0,
                title_source TEXT NOT NULL DEFAULT 'auto');
              CREATE TABLE IF NOT EXISTS local_window_turns (
                id TEXT PRIMARY KEY,window_id TEXT NOT NULL REFERENCES local_windows(id),client_id TEXT NOT NULL,
                text TEXT NOT NULL,images TEXT NOT NULL DEFAULT '[]',status TEXT NOT NULL,final_text TEXT NOT NULL DEFAULT '',
                error TEXT NOT NULL DEFAULT '',boot_id TEXT NOT NULL DEFAULT '',auto_decided INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,finished_at TEXT,UNIQUE(window_id,client_id));
              CREATE TABLE IF NOT EXISTS local_window_events (
                seq INTEGER PRIMARY KEY AUTOINCREMENT,window_id TEXT NOT NULL REFERENCES local_windows(id),
                turn_id TEXT NOT NULL DEFAULT '',kind TEXT NOT NULL,payload TEXT NOT NULL,created_at TEXT NOT NULL);
              CREATE INDEX IF NOT EXISTS idx_local_events_window ON local_window_events(window_id,seq);
              CREATE TABLE IF NOT EXISTS local_window_pushes (
                window_id TEXT NOT NULL,turn_id TEXT NOT NULL,message_id TEXT NOT NULL,created_at TEXT NOT NULL,
                PRIMARY KEY(window_id,turn_id));
              CREATE TABLE IF NOT EXISTS local_window_title_jobs (
                window_id TEXT PRIMARY KEY REFERENCES local_windows(id),state TEXT NOT NULL,
                started_at TEXT NOT NULL,finished_at TEXT,error TEXT NOT NULL DEFAULT '');
            ''')
            columns = {row['name'] for row in db.execute('PRAGMA table_info(local_windows)')}
            if 'title_source' not in columns:
                # Old windows keep names the owner typed; defaults may be auto-titled.
                db.execute("ALTER TABLE local_windows ADD COLUMN title_source TEXT NOT NULL DEFAULT 'auto'")
                db.execute("UPDATE local_windows SET title_source='custom' "
                           "WHERE title<>'新窗口' AND title NOT GLOB '本地窗口 [0-9][0-9]'")
            if 'agent_id' not in columns:
                db.execute("ALTER TABLE local_windows ADD COLUMN agent_id TEXT NOT NULL DEFAULT 'daxiaojie'")
            db.execute('CREATE INDEX IF NOT EXISTS idx_local_windows_agent ON local_windows(agent_id,archived)')
            # Windows started before auto-naming keep their default title; name them now.
            for row in db.execute("SELECT w.id,w.title,t.text FROM local_windows w JOIN local_window_turns t "
                                  "ON t.id=(SELECT id FROM local_window_turns WHERE window_id=w.id ORDER BY rowid LIMIT 1) "
                                  "WHERE w.title_source='auto' AND (w.title='新窗口' OR w.title GLOB '本地窗口 *')").fetchall():
                title = self._auto_title(row['text'], 0)
                if title and title != row['title']:
                    db.execute('UPDATE local_windows SET title=? WHERE id=?', (title, row['id']))

    @property
    def connected(self): return bool(self.bridge and self.bridge.connected)

    def _event(self, db, window_id, turn_id, kind, payload):
        db.execute('INSERT INTO local_window_events(window_id,turn_id,kind,payload,created_at) VALUES(?,?,?,?,?)',
                   (window_id, turn_id, kind, encode(payload), now()))

    def connection_changed(self, connected):
        with self.changed: self.changed.notify_all()

    def require(self):
        if not self.enabled: raise WindowConflict('本地窗口功能未开启')

    def require_agent(self, agent_id):
        self.require()
        if agent_id not in self.assistants: raise ValueError('助手窗口未开启')

    def _project(self, window):
        self.require_agent(window['agent_id'])
        return self.assistants[window['agent_id']]['project']

    def _rest(self, window, method, path='/bridge/sessions', *, query=None, body=None):
        query = dict(query or {}, project=self._project(window))
        return self.bridge.rest(method, path, query=query, body=body)

    def _send(self, window, payload):
        self.bridge.send(dict(payload, project=self._project(window)))

    def window(self, identity, db=None, archived=False):
        self.require()
        if not isinstance(identity, str) or not ID.fullmatch(identity): raise ValueError('窗口不存在')
        if db is None:
            with self.store.connect() as conn: return self.window(identity, conn, archived)
        row = db.execute('SELECT * FROM local_windows WHERE id=?', (identity,)).fetchone()
        if not row or row['archived'] and not archived: raise ValueError('窗口不存在或已归档')
        return dict(row)

    def listing(self, archived=False, agent_id='daxiaojie'):
        if not self.enabled: return {'enabled': False, 'connected': False, 'windows': []}
        self.require_agent(agent_id)
        with self.store.connect() as db:
            rows = [dict(r) for r in db.execute('SELECT w.*,(SELECT COUNT(*) FROM local_window_turns t WHERE t.window_id=w.id) AS turn_count FROM local_windows w WHERE archived=? AND agent_id=? ORDER BY number', (int(archived),agent_id))]
            for row in rows:
                latest = db.execute('SELECT id,status,error FROM local_window_turns WHERE window_id=? ORDER BY rowid DESC LIMIT 1', (row['id'],)).fetchone()
                row['latest_turn'] = dict(latest) if latest else None
                row['connected'] = self.connected
        return {'enabled': True, 'connected': self.connected, 'windows': rows, 'shared_directory': True}

    def create(self, title='', title_source=None, agent_id='daxiaojie'):
        self.require_agent(agent_id)
        if not self.connected: raise BridgeUnavailable('Bridge 未连接，暂时不能新建窗口')
        title = self._title(title)
        if title_source not in (None, 'auto', 'custom'): raise ValueError('窗口名称来源无效')
        if title_source is None:
            # Older pages send only the title; a default name may still be auto-titled.
            title_source = 'custom' if title and not DEFAULT_TITLE.fullmatch(title) else 'auto'
        identity = uuid.uuid4().hex
        stamp = now()
        with self.mutation:
            with self.store.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                number = db.execute('SELECT COALESCE(MAX(number),0)+1 FROM local_windows').fetchone()[0]
                db.execute('INSERT INTO local_windows(id,number,title,session_key,created_at,updated_at,title_source,agent_id) VALUES(?,?,?,?,?,?,?,?)',
                           (identity, number, title or f'本地窗口 {number:02}', 'web:'+agent_id+':'+identity, stamp, stamp, title_source, agent_id))
            try:
                self._provision(self.window(identity))
            except BridgeUnavailable:
                # The server may have created it before the HTTP response was lost.
                with self.store.connect() as db: db.execute("UPDATE local_windows SET status='creating' WHERE id=?", (identity,))
                raise BridgeUnavailable('创建结果待核对，窗口已保留；恢复连接后会自动核对，请勿重复创建') from None
        return self.snapshot(identity)

    @staticmethod
    def _title(title):
        if not isinstance(title, str) or len(title)>80: raise ValueError('窗口名称最多 80 字')
        return ' '.join(title.split())

    @staticmethod
    def _auto_title(text, images):
        """A temporary tab name until a native/generated title or owner rename."""
        if not isinstance(text, str): return ''
        line = next((part for part in (value.strip() for value in text.splitlines()) if part), '')
        value = ' '.join(line.split())
        if not value: value = '图片消息' if images else ''
        return value[:AUTO_TITLE_LIMIT-1]+'…' if len(value)>AUTO_TITLE_LIMIT else value

    def _provision(self, window):
        data = self._rest(window, 'GET', query={'session_key': window['session_key']})
        sessions = data.get('sessions') or []
        if len(sessions)>1: raise WindowConflict('窗口存在多个远端会话，请先核对，未自动切换')
        session = sessions[0] if sessions else self._rest(window, 'POST', body={'session_key':window['session_key'],'name':window['title']})
        with self.store.connect() as db:
            db.execute("UPDATE local_windows SET session_id=?,status='ready',updated_at=? WHERE id=?", (session['id'], now(), window['id']))
            self._event(db, window['id'], '', 'window', {})

    def update(self, identity, body):
        if not body or set(body)-{'title','push_mode'}: raise ValueError('只支持修改名称和推送方式')
        with self.mutation, self.store.connect() as db:
            self.window(identity, db)
            if 'title' in body:
                title = self._title(body['title'])
                if not title: raise ValueError('窗口名称不能为空')
                db.execute("UPDATE local_windows SET title=?,title_source='custom' WHERE id=?",(title,identity))
            if 'push_mode' in body:
                if body['push_mode'] not in ('off','manual','auto'): raise ValueError('推送方式无效')
                db.execute('UPDATE local_windows SET push_mode=? WHERE id=?',(body['push_mode'],identity))
            db.execute('UPDATE local_windows SET updated_at=? WHERE id=?',(now(),identity))
            self._event(db,identity,'','window',{})
        return self.snapshot(identity)

    def send(self, identity, text, client_id, images=None):
        if not isinstance(text,str) or not text.strip() and not images or len(text)>32000: raise ValueError('请输入消息，最多 32000 字')
        if not isinstance(client_id,str) or not ID.fullmatch(client_id): raise ValueError('消息需要有效的请求编号')
        if text.lstrip().startswith(('/', '!')): raise ValueError('本地窗口暂不支持斜杠或 Shell 快捷命令，请使用窗口内的操作按钮')
        images = self._images(images or [])
        with self.mutation:
            with self.store.connect() as db:
                window = self.window(identity,db)
                previous=db.execute('SELECT * FROM local_window_turns WHERE window_id=? AND client_id=?',(identity,client_id)).fetchone()
                if previous:
                    if previous['text']!=text or json.loads(previous['images'])!=images: raise WindowConflict('同一请求编号对应了不同内容')
                    return self.snapshot(identity)
                current=db.execute('SELECT status FROM local_window_turns WHERE window_id=? ORDER BY rowid DESC LIMIT 1',(identity,)).fetchone()
                if current and current['status'] in ACTIVE: raise WindowConflict('此窗口仍有任务进行中或待核对，请处理后再发送')
                if window['status']!='ready': raise WindowConflict('窗口尚未准备好，请稍后核对')
                if not self.connected: raise BridgeUnavailable('Bridge 未连接，内容已保留，请恢复连接后发送')
                turn=uuid.uuid4().hex
                first=not db.execute('SELECT 1 FROM local_window_turns WHERE window_id=? LIMIT 1',(identity,)).fetchone()
                db.execute("INSERT INTO local_window_turns(id,window_id,client_id,text,images,status,created_at) VALUES(?,?,?,?,?,'sending',?)",
                           (turn,identity,client_id,text,encode(images),now()))
                if first and window['title_source']=='auto':
                    title=self._auto_title(text,images)
                    if title and title!=window['title']:
                        db.execute('UPDATE local_windows SET title=? WHERE id=?',(title,identity))
                        self._event(db,identity,turn,'window',{})
                self._event(db,identity,turn,'user',{'text':text})
            try:
                self._send(window, {'type':'message','msg_id':turn,'reply_ctx':turn,'session_key':window['session_key'],
                                  'user_id':identity,'user_name':'网页用户','content':text,'images':images})
            except Exception:
                with self.store.connect() as db:
                    db.execute("UPDATE local_window_turns SET status='unknown',error='发送结果待核对，未自动重发' WHERE id=? AND status='sending'",(turn,))
                raise BridgeUnavailable('发送结果待核对，未自动重发，请刷新窗口查看') from None
        return self.snapshot(identity)

    @staticmethod
    def _images(images):
        if not isinstance(images,list) or len(images)>4: raise ValueError('最多添加 4 张图片')
        result=[]
        for image in images:
            if not isinstance(image,dict) or image.get('mime_type') not in ('image/png','image/jpeg','image/webp','image/gif'): raise ValueError('图片格式不支持')
            try: raw=base64.b64decode(image.get('data',''),validate=True)
            except (ValueError,TypeError): raise ValueError('图片数据无效') from None
            if not raw or len(raw)>10*1024*1024: raise ValueError('单张图片必须小于 10 MB')
            result.append({'mime_type':image['mime_type'],'data':image['data'],'file_name':Path(str(image.get('file_name') or 'image')).name[:100]})
        return result

    def receive(self, frame):
        if frame.get('type') in ('pong','register_ack'): return
        key=frame.get('session_key');ctx=frame.get('reply_ctx') or frame.get('preview_handle') or ''
        with self.mutation, self.store.connect() as db:
            window=db.execute('SELECT * FROM local_windows WHERE session_key=? AND archived=0',(key,)).fetchone()
            if window is None:return
            turn=db.execute('SELECT * FROM local_window_turns WHERE id=? AND window_id=?',(ctx,window['id'])).fetchone()
            if turn is None:return # Never route a frame by active UI selection.
            kind=frame.get('type')
            if kind=='turn_ack':
                db.execute("UPDATE local_window_turns SET status=?,boot_id=? WHERE id=? AND status IN ('sending','unknown')",('accepted' if frame.get('status')=='accepted' else 'sending',frame.get('boot_id',''),ctx))
            elif kind=='turn_result':
                if turn['status'] in ('completed','failed','stopped','interrupted'):return
                status='completed' if frame.get('status')=='completed' else 'stopped' if turn['status']=='stopping' else 'failed'
                db.execute('UPDATE local_window_turns SET status=?,final_text=?,error=?,boot_id=?,finished_at=? WHERE id=?',
                    (status,frame.get('final_text',''),str(frame.get('error',''))[:1000],frame.get('boot_id',''),now(),ctx))
            elif kind=='typing_start':
                db.execute("UPDATE local_window_turns SET status='running' WHERE id=? AND status IN ('sending','accepted')",(ctx,))
            elif kind=='error' and frame.get('code')=='turn_cache_full':
                db.execute("UPDATE local_window_turns SET status='failed',error='Bridge 回合缓存已满，请稍后处理' WHERE id=?",(ctx,))
            if kind not in ('typing_stop','typing_start','turn_ack'):
                self._event(db,window['id'],ctx,kind,frame)
            db.execute('UPDATE local_windows SET updated_at=? WHERE id=?',(now(),window['id']))
        with self.changed:self.changed.notify_all()

    def reconcile(self, identity):
        with self.mutation:
            window=self.window(identity)
            if window['status']=='creating':
                self._provision(window);window=self.window(identity)
            with self.store.connect() as db:
                turn=db.execute('SELECT * FROM local_window_turns WHERE window_id=? ORDER BY rowid DESC LIMIT 1',(identity,)).fetchone()
            request=turn['id'] if turn else ''
            detail=self._rest(window, 'GET','/bridge/sessions/'+window['session_id'],query={'session_key':window['session_key'],'request_id':request})
            if detail.get('turn') and turn and turn['status'] in ACTIVE:
                self.receive(detail['turn'])
            with self.store.connect() as db:
                db.execute('UPDATE local_windows SET agent_session_id=? WHERE id=?',(detail.get('agent_session_id',''),identity))
                if turn and turn['status'] in ACTIVE:
                    fresh=db.execute('SELECT status FROM local_window_turns WHERE id=?',(request,)).fetchone()['status']
                    if fresh in ACTIVE:
                        if turn['status']=='stopping' and not detail.get('busy'):
                            # An explicit stop is confirmed by an idle engine, even without a cached result.
                            db.execute("UPDATE local_window_turns SET status='stopped',finished_at=? WHERE id=?",(now(),request))
                        elif not detail.get('busy') and not detail.get('turn'):
                            # A restarted server cannot prove whether a submission executed.
                            db.execute("UPDATE local_window_turns SET status='interrupted',error='执行状态无法恢复；请核对已有产物后继续，未自动重发',finished_at=? WHERE id=?",(now(),request))
                        else:
                            status='waiting' if detail.get('permission') else ('running' if detail.get('busy') else fresh)
                            db.execute('UPDATE local_window_turns SET status=? WHERE id=?',(status,request))
                # Permission prompts are snapshots, not replayable authorization grants.
                permission=detail.get('permission')
                latest=db.execute("SELECT payload FROM local_window_events WHERE window_id=? AND kind='permission' ORDER BY seq DESC LIMIT 1",(identity,)).fetchone()
                if not latest or json.loads(latest['payload'])!=permission:self._event(db,identity,request,'permission',permission)
        return detail

    def resolve(self, identity, request_id, action, answer=None):
        with self.mutation:
            self.reconcile(identity)
            snap=self.snapshot(identity);permission=snap['permission']
            if not permission or permission['request_id']!=request_id: raise WindowConflict('这条审批已失效，请查看当前请求')
            allowed=action in ('perm:allow','perm:deny') or permission.get('is_question') and isinstance(action,str) and action.startswith('askq:') and len(action)<4000
            if not allowed: raise ValueError('审批操作无效')
            if action=='askq:answer' and (not isinstance(answer,str) or not answer.strip() or len(answer)>3000):raise ValueError('请输入有效回答')
            window=snap['window'];turn=snap['turns'][-1]
            self._send(window, {'type':'card_action','session_key':window['session_key'],'reply_ctx':turn['id'],
                              'request_id':request_id,'action':action,'answer':answer or ''})
            # Remain pending until the engine confirms removal/change of the request.
            with self.store.connect() as db:self._event(db,identity,turn['id'],'permission_submitted',{'request_id':request_id,'action':action,'answer':answer or ''})
        return {'submitted':True}

    def stop(self, identity):
        with self.mutation:
            window=self.window(identity)
            with self.store.connect() as db:
                turn=db.execute('SELECT * FROM local_window_turns WHERE window_id=? ORDER BY rowid DESC LIMIT 1',(identity,)).fetchone()
                if not turn or turn['status'] not in ACTIVE:return {'stopped':True}
                db.execute("UPDATE local_window_turns SET status='stopping' WHERE id=?",(turn['id'],))
            self._send(window, {'type':'message','msg_id':uuid.uuid4().hex,'reply_ctx':turn['id'],
                              'session_key':window['session_key'],'user_id':identity,'content':'/stop'})
        return {'stopping':True}

    def archive(self, identity, delete_remote=False):
        with self.mutation:
            window=self.window(identity)
            if not self.connected:raise BridgeUnavailable('请连接恢复后归档，确保任务已停止')
            detail=self.reconcile(identity)
            if detail.get('busy'):raise WindowConflict('请先停止正在执行的任务，再归档窗口')
            if delete_remote:
                self._rest(window, 'DELETE','/bridge/sessions/'+window['session_id'],query={'session_key':window['session_key']})
            with self.store.connect() as db:
                db.execute('UPDATE local_windows SET archived=1,updated_at=? WHERE id=?',(now(),identity))
                self._event(db,identity,'','archived',{})
        return {'archived':True}

    def restore(self, identity):
        """Unhide the original session without creating or running a replacement."""
        with self.mutation:
            window = self.window(identity, archived=True)
            if window['archived']:
                if not self.connected:
                    raise BridgeUnavailable('请连接恢复后移出归档，以核对原会话')
                data = self._rest(window, 'GET', query={'session_key': window['session_key']})
                if not any(s.get('id') == window['session_id'] for s in (data.get('sessions') or [])):
                    raise WindowConflict('原会话已不存在，记录仍保留，无法恢复为可聊天窗口')
                with self.store.connect() as db:
                    db.execute('UPDATE local_windows SET archived=0,updated_at=? WHERE id=?', (now(), identity))
                    self._event(db, identity, '', 'restored', {})
        return self.snapshot(identity)

    def snapshot(self, identity):
        with self.store.connect() as db:
            window=self.window(identity,db,archived=True)
            media_base = '/api/local-windows' if window['agent_id']=='daxiaojie' else '/api/agents/'+window['agent_id']+'/windows'
            turns=[dict(r) for r in db.execute('SELECT * FROM (SELECT rowid AS ordering,* FROM local_window_turns WHERE window_id=? ORDER BY rowid DESC LIMIT 100) ORDER BY ordering',(identity,))]
            events=[dict(r) for r in db.execute('SELECT * FROM (SELECT * FROM local_window_events WHERE window_id=? ORDER BY seq DESC LIMIT 1000) ORDER BY seq',(identity,))]
            permission=None;submitted=None
            for event in events:
                event['payload']=json.loads(event['payload'])
                if event['kind']=='permission':permission=event['payload'];submitted=None
                elif event['kind']=='permission_submitted':submitted=event['payload']
            if not turns or turns[-1]['status'] not in ACTIVE:permission=None
            messages=[]
            for turn in turns:
                images=json.loads(turn.pop('images'));turn.pop('ordering',None)
                messages.append({'id':'user:'+turn['id'],'sender':'user','type':'text','text':turn['text'],
                    'images':[f'{media_base}/{identity}/media/{turn["id"]}/input/{i}' for i in range(len(images))]})
                terminal=turn['status'] in ('completed','failed','stopped','interrupted')
                preview=None;progress=None;notes=[]
                for event in events:
                    if event['turn_id']!=turn['id']:continue
                    payload=event['payload'];kind=event['kind'];eid='event:'+str(event['seq'])
                    if kind in ('preview_start','update_message','reply_stream'):
                        content=payload.get('content') or payload.get('full_text') or ''
                        decoded=progress_content(content)
                        if decoded is not None:progress=decoded
                        else:preview={'id':'preview:'+turn['id'],'sender':'bot','type':'text','text':content}
                    elif kind=='delete_message':preview=None
                    elif kind in ('reply','card','buttons'):
                        card=payload.get('card');text=payload.get('content','')
                        if card: text='\n'.join(str(e.get('content') or e.get('text') or '') for e in card.get('elements',[]))
                        decoded=progress_content(text)
                        if decoded is not None:progress=decoded
                        elif text and text!=turn['final_text']:notes.append({'kind':'info','text':text})
                    elif kind in ('image','file'):
                        messages.append({'id':eid,'sender':'bot','type':kind,'text':payload.get('file_name') or '附件',
                            'url':f'{media_base}/{identity}/media/{turn["id"]}/{event["seq"]}/0'})
                records=dict(progress or {'items': [], 'truncated': False})
                if progress is None:records['items']=notes[-200:]
                records['state']=turn['status']
                records['duration']=turn_duration(turn)
                messages.append({'id':'progress:'+turn['id'],'turn_id':turn['id'],'sender':'bot',
                                 'type':'progress','progress':records})
                if terminal:
                    text=turn['final_text'] or turn['error'] or ('任务已停止' if turn['status']=='stopped' else '本轮没有文字结果')
                    if window['agent_id'] == 'daxiaojie':
                        context = claude_context_remaining(window.get('agent_session_id'), turn.get('finished_at'))
                    elif window['agent_id'] == 'hakimi':
                        context = antigravity_context_remaining(window.get('agent_session_id'), turn.get('finished_at'))
                    else:
                        context = ''
                    footer=reply_footer_lines(window['agent_id'], records.get('duration'), context)
                    if turn['status']=='completed' and turn['final_text']:
                        # A finished answer is a normal reply, not a titled card.
                        messages.append({'id':'result:'+turn['id'],'sender':'bot','type':'text','text':turn['final_text'],'footer':footer})
                    else:
                        messages.append({'id':'result:'+turn['id'],'sender':'bot','type':'card','text':text,
                            'card':{'title':'执行状态','markdown':text,'color':'orange'},'footer':footer})
                elif preview: messages.append(preview)
            pushes=[dict(r) for r in db.execute('SELECT p.turn_id,d.status,d.receipt,d.error FROM local_window_pushes p JOIN message_deliveries d ON d.message_id=p.message_id AND d.channel=\'feishu\' WHERE p.window_id=?',(identity,))]
            cursor=db.execute('SELECT COALESCE(MAX(seq),0) FROM local_window_events WHERE window_id=?',(identity,)).fetchone()[0]
        return {'window':window,'turns':turns,'messages':messages,'permission':permission,'permission_submitted':submitted,
                'pushes':pushes,'cursor':cursor,'connected':self.connected}

    def media(self, identity, turn, source, index):
        self.window(identity,archived=True)
        with self.store.connect() as db:
            row=db.execute('SELECT images FROM local_window_turns WHERE window_id=? AND id=?',(identity,turn)).fetchone()
            if not row:raise ValueError('附件不存在')
            if source=='input':
                images=json.loads(row['images'])
                if not 0<=index<len(images):raise ValueError('附件不存在')
                item=images[index]
            else:
                event=db.execute("SELECT payload FROM local_window_events WHERE window_id=? AND turn_id=? AND seq=? AND kind IN ('image','file')",(identity,turn,int(source))).fetchone()
                if not event:raise ValueError('附件不存在')
                item=json.loads(event['payload'])
        return base64.b64decode(item['data']),item.get('mime_type','application/octet-stream'),Path(item.get('file_name','attachment')).name

    def queue_push(self, identity, turn_id=None, urgent=False, automatic=False):
        from reminder_core.capabilities.window_push import publish
        return publish(self,identity,turn_id,urgent,automatic)

    def _watch(self):
        while not self.stopped.wait(2):
            if not self.connected:continue
            try:
                with self.store.connect() as db:
                    identities=[r[0] for r in db.execute('SELECT id FROM local_windows WHERE archived=0')]
                for identity in identities:
                    if self.stopped.is_set():break
                    try:
                        self.reconcile(identity)
                        with self.store.connect() as db:
                            turns=[r[0] for r in db.execute("SELECT id FROM local_window_turns WHERE window_id=? AND status='completed' AND auto_decided=0",(identity,))]
                        for turn in turns:self.queue_push(identity,turn,automatic=True)
                    except BridgeUnavailable:break
                    except ValueError:continue
                self.titles.poll()
            except Exception:LOG.exception('Local-window reconciliation failed')

    def close(self):
        self.stopped.set()
        if self.bridge:self.bridge.close()
        if self.thread:self.thread.join(15)
        if self.titles:self.titles.close()
        with self.changed:self.changed.notify_all()
