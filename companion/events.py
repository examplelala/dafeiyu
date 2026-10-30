"""Observe existing records, publish factual pet events, never execute tasks."""
from contextlib import closing, contextmanager
import datetime as dt,hashlib,json,sqlite3,threading,time,webbrowser
if __package__:
 from .common import DATA,TZ,WORKBENCH,PetClient,memory,read_json,write_json,stamp
 from .context import snapshot
else:
 from common import DATA,TZ,WORKBENCH,PetClient,memory,read_json,write_json,stamp
 from context import snapshot

if __package__:
 from .speech import Speaker, quiet
else:
 from speech import Speaker, quiet

class EventFeed:
 def __init__(self,path=None):
  self.path=path or DATA/'events.sqlite3';self.path.parent.mkdir(parents=True,exist_ok=True)
  self.notify=None
  with self.connect() as db:
   db.execute("CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY,title TEXT,text TEXT,url TEXT,created_at TEXT,state TEXT DEFAULT 'pending')")
   db.execute('CREATE TABLE IF NOT EXISTS cursors(id TEXT PRIMARY KEY,value TEXT)')
 @contextmanager
 def connect(self):
  with closing(sqlite3.connect(self.path,timeout=5)) as db:
   with db:yield db
 def observe(self,records):
  current={}
  for kind in ('runs','notices','auto','reminders'):
   for record in records[kind]:
    if kind=='auto':value=str(record['status'])+':'+str(record['rounds'])
    else:value=record['status']+(':'+record['notify_at'] if kind=='reminders' else '')
    current[kind+':'+record['id']]=value
  with self.connect() as db:
   previous=dict(db.execute('SELECT id,value FROM cursors'))
   first=not previous
   for kind in ('runs','notices','auto'):
    for row in records[kind]:
     key=kind+':'+row['id'];value=current[key]
     if first or previous.get(key)==value:continue
     event=describe_event(kind,row,records)
     if event:self._insert(db,key+':'+value,*event)
   now=dt.datetime.now(TZ)
   for row in records['reminders']:
    try:due=dt.datetime.fromisoformat(row['notify_at'])
    except (TypeError,ValueError):continue
    if row['status'] in ('scheduled','legacy') and dt.timedelta(0)<=now-due<=dt.timedelta(minutes=2):
     self._insert(db,'reminder:'+row['id']+':'+row['notify_at'],'到时间啦','小鱼提醒你：'+row['title']+'。', 'http://127.0.0.1:8765/?fish=items')
   db.execute("INSERT OR REPLACE INTO cursors VALUES('__initialized__','1')")
   for key,value in current.items():db.execute('INSERT OR REPLACE INTO cursors VALUES(?,?)',(key,value))
 def _insert(self,db,key,title,text,url):
  db.execute('INSERT OR IGNORE INTO events(id,title,text,url,created_at) VALUES(?,?,?,?,?)',(hashlib.sha256(key.encode()).hexdigest(),title,text,url,stamp()))
 def add(self,key,title,text,url='http://127.0.0.1:8765/'):
  with self.connect() as db:self._insert(db,key,title,text,url)
 def rows(self,limit=40):
  with self.connect() as db:
   db.row_factory=sqlite3.Row
   return [dict(r) for r in db.execute('SELECT * FROM events ORDER BY rowid DESC LIMIT ?',(limit,))]
 def flush_one(self,pet):
  with self.connect() as db:
   db.row_factory=sqlite3.Row
   row=db.execute("SELECT * FROM events WHERE state='pending' ORDER BY CASE WHEN title='小鱼来找你聊聊' THEN 1 ELSE 0 END,rowid LIMIT 1").fetchone()
   if not row:return
   age=dt.datetime.now(TZ)-dt.datetime.fromisoformat(row['created_at'])
   muted=read_json(DATA/'preferences.json',{}).get('muted_until','')
   if age>dt.timedelta(minutes=2) or (muted and muted>stamp()):
    db.execute("UPDATE events SET state='quiet' WHERE id=?",(row['id'],));return
   if row['title']!='小鱼来找你聊聊':db.execute("UPDATE events SET state='quiet' WHERE state='pending' AND title='小鱼来找你聊聊'")
   delivered=False
   try:
    pet.say(row['text'][:260],18000);delivered=True
   except Exception:pass
   # 飞书端与桌面端同步；但“通知已发飞书”这类事件本身已经走过通知通道，避免重复。
   if self.notify and row['title'] not in ('工作台有新通知','飞书通知有回执啦'):
    try:
     if self.notify(row['text'][:1800],row['id']):delivered=True
    except Exception:pass
   if delivered:
    db.execute("UPDATE events SET state='shown' WHERE id=?",(row['id'],))
    return True


def describe_event(kind,row,records):
 base='http://127.0.0.1:8765/'
 if kind=='runs':
  task=next((t for t in records['tasks'] if t['id']==row['task_id']),{})
  title=task.get('title','这次检查');url=base+'?fish=execution&id='+row['id']
  if row['status']=='running':return title,'收到，我来忙这件事啦：'+title+'。',url
  if row['status']=='completed':
   try:result=json.loads(row['result'])
   except Exception:result={}
   if task.get('action')=='scan':text='检查好啦～'+('这次安排了 '+str(len(result['created']))+' 条提醒。' if result.get('created') else '这次没有新增提醒，详细结果已保存。')
   elif task.get('action')=='notify':text='通知内容已准备好，发送结果会单独记录。'
   else:text='查好啦～'+str(result.get('summary') or '结果已经放进执行记录，来看看吧。')[:180]
   return title,text,url
  if row['status'] in ('failed','partial','expired','interrupted'):
   error=row.get('error','')
   detail='模型网关暂时联系不上。' if ('17864' in error or '10061' in error) else '这次没有完整完成，原因已放进执行记录。'
   return title,'这次遇到一点状况：'+detail,url
 if kind=='notices' and row['status']=='sent':
  content=(row.get('text') or '').strip()
  if content:
   first,sep,rest=content.partition('\n\n')
   if sep and first.startswith('🐟') and '来提醒你啦' in first:content=rest.strip()
   return '工作台有新通知',content[:250],base+'?fish=work'
  return '飞书通知有回执啦','通知已提交给飞书，发送回执保存好了～',base+'?fish=work'
 if kind=='auto' and row['status'] in ('completed','paused'):
  return row['title'],'这一批推进结束啦～「'+row['title']+'」的进展放在工作台里了。',base+'?fish=auto'
 return None

class Observer(threading.Thread):
 def __init__(self,feed,stop,activity=lambda: (False,0)):
  super().__init__(daemon=True);self.feed=feed;self.stop=stop;self.pet=PetClient();self.last_status=None;self.next_bubble=0;self.last_error='';self.activity=activity;self.speaker=Speaker(self.pet,feed,stop,activity)
 def run(self):
  while not self.stop.is_set():
   try:
    data=snapshot();self.feed.observe(data)
    active=next((t for t in data['tasks'] if t['status']=='running'),None)
    if not active:active=next((t for t in data['auto'] if t['status']=='running'),None)
    muted=quiet()
    marker=(active['id'] if active else None,muted)
    if marker!=self.last_status:
     self.pet.status('working',active['title']) if active and not muted else self.pet.status()
     self.last_status=marker
    if time.monotonic()>=self.next_bubble:
     if not self.activity()[0] and self.feed.flush_one(self.pet):self.speaker.note()
     self.next_bubble=time.monotonic()+19
    result=self.pet.call('/dsh-pet-7340/menu/events?owner=工作台');clicks=result.get('events',result)
    for label,value in clicks.items():
     if not value:continue
     if label=='打开工作台':webbrowser.open('http://127.0.0.1:8765/')
     elif label=='和小鱼聊聊':webbrowser.open('http://127.0.0.1:8765/fish')
     elif label=='查看最近结果':webbrowser.open(next((r['url'] for r in self.feed.rows() if '?fish=' in r['url']),'http://127.0.0.1:8765/'))
     elif label=='安静一小时':write_json(DATA/'preferences.json',{'muted_until':(dt.datetime.now(TZ)+dt.timedelta(hours=1)).isoformat(timespec='seconds')})
    self.speaker.poll(data)
    self.last_error=''
   except Exception as exc:self.last_error=str(exc)[:300]
   self.stop.wait(2)
