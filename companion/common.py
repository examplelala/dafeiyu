"""Local-only configuration and original DSH-PET API adapter."""
import datetime as dt
import json,os,secrets,threading,urllib.request,urllib.error,urllib.parse
from pathlib import Path

ROOT=Path(__file__).resolve().parent
import sys as _sys
if str(ROOT.parent) not in _sys.path:_sys.path.insert(0,str(ROOT.parent))
DATA=Path(os.environ.get('FISH_DATA',ROOT/'data'))
WORKBENCH=Path(os.environ.get('FISH_WORKBENCH', str(ROOT.parent/'workbench')))
DB=WORKBENCH/'reminder.sqlite3'
HOME=DATA/'pet-home'
TZ=dt.timezone(dt.timedelta(hours=8))
DEFAULT_MEMORY={'name':'小鱼','user_name':'你','notes':'说话温柔、机灵、稍微俏皮，避免频繁打扰。重要通知先说结论和时间。'}
PERSONA=(ROOT/'prompt.md').read_text(encoding='utf-8').strip()
LOCK=threading.RLock()
OPENER=urllib.request.build_opener(urllib.request.ProxyHandler({}))

def stamp():return dt.datetime.now(TZ).isoformat(timespec='seconds')
def read_json(path, default=None):
 try:return json.loads(Path(path).read_text(encoding='utf-8-sig'))
 except FileNotFoundError:return default

def write_json(path, value):
 path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
 temporary=path.with_name(path.name+'.tmp')
 with LOCK:
  temporary.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8');temporary.replace(path)

def secret():
 DATA.mkdir(parents=True,exist_ok=True)
 path=DATA/'bridge.key'
 with LOCK:
  if not path.exists():
   fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
   with os.fdopen(fd,'w') as f:f.write(secrets.token_urlsafe(32))
  return path.read_text().strip()

def memory():return DEFAULT_MEMORY|read_json(DATA/'memory.json',{})
def save_memory(value):
 if not isinstance(value,dict) or set(value)-set(DEFAULT_MEMORY):raise ValueError('仅支持名字、称呼和长期记忆')
 result=memory()|value
 for key,limit in [('name',30),('user_name',30),('notes',6000)]:
  if not isinstance(result[key],str) or len(result[key])>limit or (key!='notes' and not result[key].strip()):raise ValueError('记忆内容格式或长度不合适')
 write_json(DATA/'memory.json',result);return result

def request(url, body=None, headers=None, timeout=8, method=None):
 data=json.dumps(body,ensure_ascii=False).encode() if body is not None else None
 req=urllib.request.Request(url,data=data,headers={'Content-Type':'application/json',**(headers or {})},method=method)
 with OPENER.open(req,timeout=timeout) as response:
  raw=response.read(4*1024*1024)
  return json.loads(raw) if raw else {}

class PetClient:
 def runtime(self):
  value=read_json(HOME/'dsh-pet/standalone-runtime.json')
  if not value or value.get('name')!='dsh-pet-standalone' or not isinstance(value.get('port'),int):raise RuntimeError('小鱼还在启动，请稍等一下')
  if not 1024<=value['port']<=65535:raise RuntimeError('桌宠端口无效')
  return value
 def call(self,path,body=None,method=None,timeout=8):
  run=self.runtime()
  if 'pet=' in path and 'surface=' not in path:path+='&surface=any'
  result=request('http://127.0.0.1:'+str(run['port'])+urllib.parse.quote(path,safe='/?=&%'),body,{'x-dsh-pet-token':run['token']},timeout,method)
  if result.get('ok') is False:raise RuntimeError(result.get('message') or result.get('reason') or '桌宠暂时没能完成这一步')
  return result
 def health(self):
  run=self.runtime();value=request('http://127.0.0.1:'+str(run['port'])+'/health')
  if value.get('name')!='dsh-pet-standalone' or value.get('pid')!=run['pid']:raise RuntimeError('桌宠运行状态已变化')
  return {'ready':True,'pid':run['pid'],'port':run['port'],'version':value.get('plugin',{}).get('version')}
 def say(self,text,duration=10000):
  lock=self.call('/dsh-pet-7340/lock?pet=main',{'ttl':5000})
  try:return self.call('/dsh-pet-7340/broadcast?pet=main&lock='+lock['lockId'],{'text':text,'duration':duration,'anim':True})
  finally:
   try:self.call('/dsh-pet-7340/lock/release?pet=main',{'lockId':lock['lockId']})
   except Exception:pass
 def status(self,state=None,task=None):
  return self.call('/dsh-pet-7340/work-status',{'state':state,'task':task},timeout=5) if state else self.call('/dsh-pet-7340/work-status',method='DELETE',timeout=5)
 def history(self):return self.call('/dsh-pet-7340/chat?pet=main&rounds=100')
 def chat(self,text):
  # An explicit chat must work even after an older tank page left display=none.
  # Enable the web surface before submitting; never retry an uncertain POST.
  with LOCK:
   config=self.call('/dsh-pet-7340/config')
   pet=next((p for p in config.get('main',{}).get('pets',[]) if p.get('id')=='main'),None)
   if pet and pet.get('display')=='none':
    self.call('/dsh-pet-7340/pet-display',{'id':'main','display':'web'})
  return self.call('/dsh-pet-7340/chat?pet=main&surface=any',{'text':text},timeout=110)
