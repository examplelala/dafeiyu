"""A narrow same-origin adapter to the local fish companion."""
import json
import threading
from .settings import BASE

COMPANION=BASE.parent/'companion'
ALLOWED_GET={'state','history'}
ALLOWED_POST={'chat','memory','quiet','hide','show','exit'}

_module = None
_module_lock = threading.Lock()

def _package():
 # Load the sibling adapter as a private package; do not pollute top-level imports.
 import importlib.util
 import sys
 global _module
 with _module_lock:
  if _module is None:
   init=COMPANION/'__init__.py'
   if not init.exists():raise RuntimeError('小鱼组件尚未安装，请使用小鱼启动器')
   spec=importlib.util.spec_from_file_location('_workbench_fish',init,submodule_search_locations=[str(COMPANION)])
   package=importlib.util.module_from_spec(spec);sys.modules[spec.name]=package
   try:
    spec.loader.exec_module(package)
    _module=package
   except Exception:
    for name in list(sys.modules):
     if name=='_workbench_fish' or name.startswith('_workbench_fish.'):sys.modules.pop(name,None)
    raise
 return _module

def companion_module(name):
 _package()
 from importlib import import_module
 return import_module('_workbench_fish.'+name)

def create_service():
 return companion_module('service').FishService()

def fish_request(action,body=None,*,service):
 if action not in (ALLOWED_GET if body is None else ALLOWED_POST):raise ValueError('不支持的小鱼操作')
 try:return service.operation(action,body)
 except (ValueError,RuntimeError):raise
 except Exception as exc:raise RuntimeError('小鱼暂时没能完成这一步：'+str(exc)[:300]) from None

def fish_notification(text, reminder=True):
 if not text:return text
 if not reminder:return text
 try:name=json.loads((COMPANION/'data/memory.json').read_text(encoding='utf-8')).get('name','小鱼')
 except (OSError,ValueError):name='小鱼'
 if not isinstance(name,str) or not 1<=len(name)<=30:name='小鱼'
 return '🐟 '+name+'来提醒你啦\n\n'+text
