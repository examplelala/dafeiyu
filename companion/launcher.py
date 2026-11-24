"""One entry point: launch the original fish and its local workbench services."""
import ctypes,json,os,shutil,socket,subprocess,sys,time,urllib.error
from pathlib import Path
from common import ROOT,DATA,HOME,WORKBENCH,PERSONA,PetClient,memory,secret,read_json,write_json,request,stamp

NODE=Path('E:/nvm/nodejs/node.exe')
RUNTIME=Path(os.environ.get('FISH_RUNTIME',ROOT/'runtime'))
ELECTRON=Path(os.environ.get('FISH_ELECTRON',ROOT/'electron/electron.exe'))
PS='C:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe'


def occupied(port):
 try:
  with socket.create_connection(('127.0.0.1',port),timeout=1):return True
 except OSError:return False

def wait_for(callback,timeout=25):
 deadline=time.monotonic()+timeout;last=None
 while time.monotonic()<deadline:
  try:return callback()
  except Exception as exc:last=exc;time.sleep(.3)
 raise RuntimeError(str(last) if last else '启动超时')

def spawn(argv,cwd,log,env=None):
 stream=open(DATA/log,'ab',buffering=0)
 try:
  return subprocess.Popen([str(a) for a in argv],cwd=cwd,env=env or os.environ.copy(),stdin=subprocess.DEVNULL,stdout=stream,stderr=stream,
    creationflags=subprocess.DETACHED_PROCESS|subprocess.CREATE_NEW_PROCESS_GROUP,close_fds=True)
 finally:stream.close()

def ensure_gateway():
 try:
  health=request('http://127.0.0.1:17864/api/healthz')
  if health.get('service')!='workbuddy-manager':raise RuntimeError('17864 被其他服务占用')
  return True
 except urllib.error.URLError:
  if occupied(17864):raise RuntimeError('17864 上的服务没有正常响应')
 base=Path('F:/workbuddymanager');values={}
 for line in (base/'.env').read_text(encoding='utf-8-sig').splitlines():
  key,sep,value=line.partition('=')
  if sep and key in ('WB_MANAGER_HOST','WB_MANAGER_PORT'):values[key]=value.strip()
 if values!={'WB_MANAGER_HOST':'127.0.0.1','WB_MANAGER_PORT':'17864'}:raise RuntimeError('网关地址配置变化，未自动启动')
 env=os.environ.copy();env.update(WB2A_LISTEN='127.0.0.1:27863',PYTHONIOENCODING='utf-8',PYTHONUTF8='1')
 spawn([PS,'-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-File',base/'windows/service-tools.ps1','start'],base,'gateway-start.log',env)
 def ready():
  if request('http://127.0.0.1:17864/api/healthz').get('service')!='workbuddy-manager':raise RuntimeError('模型网关尚未就绪')
  return True
 return wait_for(ready,30)

def ensure_workbench():
 def ready():
  data=request('http://127.0.0.1:8765/api/state')
  if 'task_view' not in data or 'settings' not in data:raise RuntimeError('8765 上不是预期的工作台')
  return data
 try:return ready()
 except urllib.error.URLError:
  if occupied(8765):raise RuntimeError('8765 上的服务没有正常响应')
 env=os.environ.copy();env.update(PYTHONIOENCODING='utf-8',PYTHONUTF8='1')
 spawn([sys.executable,WORKBENCH/'serve.py','--no-browser'],WORKBENCH,'workbench-start.log',env)
 return wait_for(ready)

def prepare_pet_config():
 folder=HOME/'dsh-pet';folder.mkdir(parents=True,exist_ok=True)
 path=folder/'main-config.jsonc'
 if not path.exists():
  write_json(path,{'whisperPrompt':PERSONA,'chatMemoryRounds':1,'notificationsEnabled':False,
    'pets':[{'id':'main','name':memory()['name'],'size':320,'balanceEnabled':False,'whisperEnabled':False,'workStatusEnabled':True,'fixedEnabled':False,'display':'desktop','position':{'corner':'bottom-right','marginX':28,'marginY':35}}]})
 else:
  # The workbench injects the full transcript; the pet's own slice only needs
  # to stay small enough for its 32 KB input check. A hand-edited .jsonc may
  # carry comments, so a parse failure leaves the file alone instead of
  # blocking every later launch.
  try:config=read_json(path,{})
  except (ValueError,OSError):return
  if isinstance(config,dict) and config.get('chatMemoryRounds')!=1:
   config['chatMemoryRounds']=1
   try:write_json(path,config)
   except OSError:pass

def harden_pet_settings():
 # A copied/moved tree inherits permissive ACLs; dsh-pet refuses to read its AI
 # settings unless the file is owner-only. Re-apply the same ACL it expects.
 path=HOME/'dsh-pet/standalone-ai.json'
 if os.name!='nt' or not path.exists():return
 try:
  import re
  flags=subprocess.CREATE_NO_WINDOW
  identity=subprocess.run(['whoami','/user','/fo','csv','/nh'],capture_output=True,text=True,creationflags=flags).stdout
  match=re.search(r'S-1-\d+(?:-\d+)+',identity)
  if not match:return
  subprocess.run(['icacls',str(path),'/inheritance:r','/grant:r','*'+match.group(0)+':F'],capture_output=True,creationflags=flags)
 except Exception:
  pass

def apply_pet_patch():
 # The launcher runs as a script from inside companion/, so the parent package
 # is not importable. Load the patch by path; a missing anchor must never block
 # the pet from starting, but a failed import must not pass silently either.
 import importlib.util
 path=Path(__file__).resolve().parent/'tools/patch_dsh_pet.py'
 if not path.is_file():raise FileNotFoundError(str(path))
 spec=importlib.util.spec_from_file_location('_fish_patch_dsh_pet',path)
 module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
 return module.apply()

def ensure_pet():
 harden_pet_settings()
 try:
  result=apply_pet_patch()
  if isinstance(result,dict) and not result.get('ok'):
   raise RuntimeError('补丁未应用：%s'%(result.get('reason') or 'unknown'))
 except Exception as exc:
  try:
   with open(DATA/'launcher.log','a',encoding='utf-8') as log:
    log.write('%s 桌宠超时补丁未应用：%s\n'%(stamp(),exc))
  except OSError:pass
 prepare_pet_config()
 pet=PetClient()
 try:pet.health();return pet,False
 except Exception:pass
 if not NODE.exists() or not ELECTRON.exists():raise RuntimeError('小鱼桌面运行环境缺失，请重新安装小鱼组件')
 entry=RUNTIME/'node_modules/dsh-pet/lib/standalone.js'
 if not entry.exists():raise RuntimeError('原版桌宠包缺失')
 env=os.environ.copy();env.update(DSH_HOME=str(HOME),DSH_PET_ELECTRON_PATH=str(ELECTRON),PYTHONIOENCODING='utf-8')
 env.pop('ELECTRON_RUN_AS_NODE',None)
 spawn([NODE,entry,'--port','8767'],ROOT,'pet.log',env)
 wait_for(pet.health,30)
 return pet,True

def ensure_adapter():
 result=request('http://127.0.0.1:8765/api/fish/health')
 if result.get('service')!='workbench-fish':raise RuntimeError('工作台尚未安装合并版小鱼适配模块')
 request('http://127.0.0.1:8765/api/fish/connect',{},headers={'X-Fish-Token':secret()})

def start():
 DATA.mkdir(parents=True,exist_ok=True);secret()
 gateway=True;gateway_error=''
 try:ensure_gateway()
 except Exception as exc:gateway=False;gateway_error=str(exc)
 workbench=ensure_workbench()
 pet,fresh=ensure_pet()
 # Start the adapter only after the pet has written its private runtime manifest.
 ensure_adapter()
 desired={'protocol':'anthropic','baseUrl':'http://127.0.0.1:8765/fish-model','model':workbench['settings']['model'],'apiKey':secret(),'enabled':True,'automaticWhispers':False,'maxTokens':1024,'timeoutMs':150000}
 current=read_json(HOME/'dsh-pet/standalone-ai.json',{})
 timeout_applied=True
 if any(current.get(k)!=v for k,v in desired.items()):
  try:pet.call('/standalone-ai/settings',desired)
  except Exception:
   # An already-running pet still enforces its old 60 s schema cap.
   # Keep the rest of the settings valid and ask for a full restart instead.
   timeout_applied=False
   try:pet.call('/standalone-ai/settings',desired|{'timeoutMs':60000})
   except Exception:pass
 if fresh:pet.call('/dsh-pet-7340/menu/item',{'owner':'工作台','labels':['打开工作台','和小鱼聊聊','查看最近结果','安静一小时'],'target':'desktop'})
 config=pet.call('/dsh-pet-7340/config')
 display=next((p.get('display') for p in config['main']['pets'] if p['id']=='main'),None)
 if display not in ('desktop','both'):pet.call('/dsh-pet-7340/pet-display',{'id':'main','display':'desktop'})
 if fresh:
  pet.say('我来啦～工作台准备好了。右键可以聊天或打开工作台。' if gateway else '我来啦～工作台准备好了，模型连接还需要检查一下。',12000)
 report={'ok':True,'pet':pet.health(),'gateway_ready':gateway,'gateway_error':gateway_error,'timeout_applied':timeout_applied,'workbench':'http://127.0.0.1:8765','chat':'http://127.0.0.1:8765/fish','started_at':stamp(),'original_package':'dsh-pet@0.3.8'}
 write_json(DATA/'launch-result.json',report)
 return report

if __name__=='__main__':
 handle=None;acquired=False
 try:
  if os.name!='nt':raise RuntimeError('请在 Windows 桌面启动小鱼')
  kernel=ctypes.windll.kernel32;kernel.CreateMutexW.restype=ctypes.c_void_p
  handle=kernel.CreateMutexW(None,False,'Local\\WorkbenchFishLauncher')
  kernel.WaitForSingleObject.argtypes=[ctypes.c_void_p,ctypes.c_uint32]
  acquired=kernel.WaitForSingleObject(handle,45000) in (0,128)
  if not acquired:raise RuntimeError('小鱼正在启动，请稍等一会儿再点')
  result=start()
  (DATA/'launch-error.json').unlink(missing_ok=True)
  if sys.stdout:print(json.dumps(result,ensure_ascii=False))
 except Exception as exc:
  DATA.mkdir(parents=True,exist_ok=True);write_json(DATA/'launch-error.json',{'time':stamp(),'error':str(exc)})
  if sys.stderr:print(str(exc),file=sys.stderr)
  if '--quiet-errors' not in sys.argv:ctypes.windll.user32.MessageBoxW(0,str(exc),'小鱼启动遇到问题',16)
  raise SystemExit(1)
 finally:
  if acquired:
   kernel.ReleaseMutex.argtypes=[ctypes.c_void_p];kernel.ReleaseMutex(handle)
  if handle:
   kernel.CloseHandle.argtypes=[ctypes.c_void_p];kernel.CloseHandle(handle)
