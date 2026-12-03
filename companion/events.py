"""Observe existing records, publish factual pet events, never execute tasks."""
from contextlib import closing, contextmanager
import datetime as dt,hashlib,json,sqlite3,threading,time,webbrowser
if __package__:
 from .common import DATA,TZ,WORKBENCH,DB,PetClient,memory,read_json,write_json,stamp
 from core.read_model import snapshot
else:
 from common import DATA,TZ,WORKBENCH,DB,PetClient,memory,read_json,write_json,stamp
 from core.read_model import snapshot

def quiet():
 value=read_json(DATA/'preferences.json',{}).get('muted_until','')
 try:return bool(value and dt.datetime.fromisoformat(value).timestamp()>time.time())
 except (ValueError,TypeError):return False

from core.infrastructure.messaging_repository import communications as build_communications, SqliteMessages

class EventFeed:
 """Compatibility view over durable message intents; no channel owns execution state."""
 def __init__(self,path=None,communications=None,feedback=None,feishu_flush=None):
  from core.infrastructure.local_store import LocalStore
  from core.communication import CommunicationService
  self.path=path or DATA/'events.sqlite3';self.path.parent.mkdir(parents=True,exist_ok=True)
  self.runtime_bound=communications is not None
  self.communications=communications or build_communications(LocalStore(self.path),stamp)
  self.feedback,self.feishu_flush=feedback,feishu_flush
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
    value=str(record['status'])+(':'+str(record['rounds']) if kind=='auto' else ':'+record['notify_at'] if kind=='reminders' else '')
    current[kind+':'+record['id']]=value
  with self.connect() as db:
   previous=dict(db.execute('SELECT id,value FROM cursors'));first='__initialized__' not in previous
   # Hosted V2 consumes committed events, never guesses execution changes from snapshots.
   if not self.runtime_bound:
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
     self._insert(db,'reminder:'+row['id']+':'+row['notify_at'],'到时间啦','小鱼提醒你：'+row['title']+'。','http://127.0.0.1:8765/?fish=items')
   db.execute("INSERT OR REPLACE INTO cursors VALUES('__initialized__','1')")
   for key,value in current.items():db.execute('INSERT OR REPLACE INTO cursors VALUES(?,?)',(key,value))
  if self.feedback:self.feedback()
  self._migrate()
 def _insert(self,db,key,title,text,url):
  db.execute('INSERT OR IGNORE INTO events(id,title,text,url,created_at) VALUES(?,?,?,?,?)',(hashlib.sha256(key.encode()).hexdigest(),title,text,url,stamp()))
 def _migrate(self):
  from core.communication import CommunicationService,identity
  from core.contracts import MessageIntent
  with self.connect() as old:
   old.row_factory=sqlite3.Row
   cursor=old.execute("SELECT value FROM cursors WHERE id='__message_migration__'").fetchone()
   rows=[dict(r) for r in old.execute('SELECT rowid AS legacy_seq,* FROM events WHERE rowid>? ORDER BY rowid LIMIT 500',(int(cursor[0]) if cursor else 0,))]
  with self.communications.store.connect() as db:
   for row in rows:
    # Title interpretation exists only in this old-record adapter, not delivery policy.
    kind='proactive' if row['title']=='小鱼来找你聊聊' else 'feedback'
    channels=('desktop',) if row['title'] in ('工作台有新通知','飞书通知有回执啦','到时间啦') else ('desktop','feishu')
    key='legacy-event:'+row['id'];mid=identity(key)
    exists=db.execute('SELECT 1 FROM message_intents WHERE id=?',(mid,)).fetchone()
    if exists:continue
    intent=MessageIntent(key=key,kind=kind,title=row['title'],text=row['text'],channels=channels,source='legacy-event',url=row['url'],priority=100 if kind=='proactive' else 10)
    SqliteMessages.publish_in(db,intent,row['created_at'])
    if row['state']!='pending':
     # Old shown combined channels: preserve as unknown, never fabricate individual success.
     status='quiet' if row['state']=='quiet' else 'unknown'
     db.execute('UPDATE message_deliveries SET status=? WHERE message_id=?',(status,mid))
  if rows:
   with self.connect() as old:
    old.execute("INSERT OR REPLACE INTO cursors VALUES('__message_migration__',?)",(str(rows[-1]['legacy_seq']),))
 def add(self,key,title,text,url='http://127.0.0.1:8765/',*,kind=None,channels=None):
  from core.contracts import MessageIntent
  from core.application.scenes import ProactiveFlow
  kind=kind or ('proactive' if title=='小鱼来找你聊聊' else 'feedback')
  intent=MessageIntent(key=key,kind=kind,title=title,text=text,channels=channels or ('desktop','feishu'),source='companion',url=url,priority=100 if kind=='proactive' else 10)
  return ProactiveFlow(self.communications).run(intent) if kind=='proactive' else self.communications.publish(intent)
 def rows(self,limit=40):
  self._migrate()
  result=[]
  for row in self.communications.messages(limit=limit):
   states={d['status'] for d in row['deliveries'] if d['channel']!='web'}
   state='shown' if states.intersection(('sent','accepted')) else 'pending' if states.intersection(('pending','retry','sending')) else 'quiet' if states and states<=set(('quiet','expired','cancelled')) else 'unknown'
   result.append(dict(row,state=state))
  return result
 def flush_one(self,pet):
  from core.communication import DeliveryService
  from core.contracts import DeliveryReceipt
  from core.channels import SendError
  self._migrate()
  if self.feedback:self.feedback()
  row=self.communications.next_pending()
  if not row:return
  if row['kind']!='proactive':
   with self.communications.store.connect() as db:
    db.execute("UPDATE message_deliveries SET status='quiet',updated_at=? WHERE status IN ('pending','retry') AND message_id IN (SELECT id FROM message_intents WHERE kind='proactive')",(stamp(),))
  def desktop(delivery):
   pet.say(delivery['text'][:260],18000)
   return DeliveryReceipt('desktop',status='accepted')
  def feishu(delivery):
   receipt=self.notify(delivery['text'][:1800],delivery['message_id'])
   if not receipt:raise SendError('未取得飞书投递结果',uncertain=True)
   return DeliveryReceipt('feishu',getattr(receipt,'message_id',''),getattr(receipt,'target',''))
  platform=DeliveryService(self.communications,{'desktop':desktop,**({'feishu':feishu} if self.notify and not self.runtime_bound else {})})
  muted=read_json(DATA/'preferences.json',{}).get('muted_until','')
  quiet_now=bool(muted and muted>stamp())
  if quiet_now:
   with self.communications.store.connect() as db:
    db.execute("UPDATE message_deliveries SET status='quiet',updated_at=? WHERE message_id=? AND status IN ('pending','retry') AND (channel='desktop' OR ?!='reminder')",(stamp(),row['id'],row['kind']))
  delivered=bool(platform.flush('desktop',limit=1,quiet=quiet_now,message_id=row['id'])['sent'])
  if self.feishu_flush:
   delivered=bool(self.feishu_flush(limit=1)['sent']) or delivered
  elif self.notify:
   delivered=bool(platform.flush('feishu',limit=1,quiet=quiet_now,message_id=row['id'])['sent']) or delivered
  return True if delivered else None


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
  super().__init__(daemon=True);self.feed=feed;self.stop=stop;self.pet=PetClient();self.last_status=None;self.next_bubble=0;self.last_error='';self.activity=activity
 def run(self):
  while not self.stop.is_set():
   try:
    data=snapshot(self.feed.communications.store.path if self.feed.runtime_bound else DB);self.feed.observe(data)
    active=next((t for t in data['tasks'] if t['status']=='running'),None)
    if not active:active=next((t for t in data['auto'] if t['status']=='running'),None)
    muted=quiet()
    marker=(active['id'] if active else None,muted)
    if marker!=self.last_status:
     self.pet.status('working',active['title']) if active and not muted else self.pet.status()
     self.last_status=marker
    if time.monotonic()>=self.next_bubble:
     if not self.activity()[0]:self.feed.flush_one(self.pet)
     self.next_bubble=time.monotonic()+19
    result=self.pet.call('/dsh-pet-7340/menu/events?owner=工作台');clicks=result.get('events',result)
    for label,value in clicks.items():
     if not value:continue
     if label=='打开工作台':webbrowser.open('http://127.0.0.1:8765/')
     elif label=='和小鱼聊聊':webbrowser.open('http://127.0.0.1:8765/?view=daxiaojie')
     elif label=='查看最近结果':webbrowser.open(next((r['url'] for r in self.feed.rows() if '?fish=' in r['url']),'http://127.0.0.1:8765/'))
     elif label=='安静一小时':write_json(DATA/'preferences.json',{'muted_until':(dt.datetime.now(TZ)+dt.timedelta(hours=1)).isoformat(timespec='seconds')})
    self.last_error=''
   except Exception as exc:self.last_error=str(exc)[:300]
   self.stop.wait(2)
