"""Install the reviewed local-windows cc-connect patch, preserving existing work.
Run from WSL after the staged tests pass. Secrets never appear in stdout.
"""
from pathlib import Path
import copy
import datetime as dt
import hashlib
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import time
import tomllib

ROOT=Path(__file__).resolve().parents[2]
STATE=ROOT/'workbench/worker-state/local-windows'
SOURCE=Path('/mnt/f/cc-connect')
STAGE=Path('/tmp/dafeiyu-bridge-preflight')
BINARY=Path('/tmp/dafeiyu-bridge-local-v1')
DEST=Path.home()/'.local/lib/cc-connect/cc-connect'
CONFIG=Path.home()/'.cc-connect/config.toml'

def dump(value,path=(),heading=None):
    lines=[heading] if heading else []
    for key,item in value.items():
        if isinstance(item,dict) or isinstance(item,list) and item and isinstance(item[0],dict):continue
        lines.append(json.dumps(key)+' = '+json.dumps(item,ensure_ascii=False))
    for key,item in value.items():
        parts=(*path,key);tag='.'.join(json.dumps(x) for x in parts)
        if isinstance(item,dict):lines+=['',*dump(item,parts,'['+tag+']')]
        elif isinstance(item,list) and item and isinstance(item[0],dict):
            for child in item:lines+=['',*dump(child,parts,'[['+tag+']]')]
    return lines

def idle():
    text=(Path.home()/'.cc-connect/logs/cc-connect.log').read_text(errors='replace')
    text=text.rsplit('msg="cc-connect is running"',1)[-1]
    pending=set()
    for line in text.splitlines():
        match=re.search(r'\bsession=(s\d+)\b',line)
        if not match:continue
        if 'msg="processing message"' in line:pending.add(match[1])
        if 'msg="turn complete"' in line:pending.discard(match[1])
    if pending:raise RuntimeError('Agent turns still active; restart aborted: '+','.join(sorted(pending)))
    pid=int(subprocess.check_output(['systemctl','--user','show','cc-connect','-p','MainPID','--value'],text=True).strip())
    if pid<=0 or Path('/proc',str(pid),'exe').resolve()!=DEST:raise RuntimeError('Service process identity changed')
    return pid

def install():
    manifest=json.loads((STATE/'cc-manifest.json').read_text())
    for item in manifest:
        file=SOURCE/item['path'];before=hashlib.sha256(file.read_bytes()).hexdigest() if file.exists() else None
        after=hashlib.sha256((STAGE/item['path']).read_bytes()).hexdigest()
        if before!=item['before'] or after!=item['after']:raise RuntimeError('Source changed after review: '+item['path'])
    old=CONFIG.read_text();config=tomllib.loads(old)
    if config.get('bridge') or any(p['name']=='daxiaojie-web' for p in config['projects']):raise RuntimeError('Bridge configuration already exists; inspect before proceeding')
    if not BINARY.is_file():raise RuntimeError('Tested binary missing')
    pid=idle()
    project=copy.deepcopy(next(p for p in config['projects'] if p['name']=='daxiaojie'))
    project.update(name='daxiaojie-web',platforms=[],reset_on_idle_mins=0)
    # Explicit user preference: local windows inherit the main channel's mode.
    project['disabled_commands']=sorted(set(project.get('disabled_commands',[])+['upgrade','new','switch','mode','model','provider','shell','restart','cd','workdir']))
    token=secrets.token_urlsafe(40)
    before,sep,after=old.partition('[[projects]]')
    if not sep:raise RuntimeError('Unexpected configuration format')
    # Keep the default clear of Windows' observed 9781-9880 TCP exclusion range.
    new=before+'\n[bridge]\nenabled = true\nport = 19810\ntoken = '+json.dumps(token)+'\n\n'+sep+after+'\n\n'+'\n'.join(dump(project,('projects',),'[[projects]]'))+'\n'
    parsed=tomllib.loads(new)
    if parsed['projects'][:-1]!=config['projects']:raise RuntimeError('Existing project settings changed')
    backup=Path.home()/'.cc-connect/backups'/('local-windows-'+dt.datetime.now().strftime('%Y%m%d-%H%M%S'))
    backup.mkdir(parents=True,mode=0o700)
    shutil.copy2(CONFIG,backup/'config.toml');shutil.copy2(DEST,backup/'cc-connect')
    for item in manifest:
        file=SOURCE/item['path']
        if file.exists():
            target=backup/'source'/item['path'];target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(file,target)
        file.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(STAGE/item['path'],file)
    # Only stop the isolated preflight server we started, never a production task.
    for entry in Path('/proc').iterdir():
        if not entry.name.isdigit():continue
        try:
            if (entry/'exe').resolve()==Path('/tmp/dafeiyu-bridge-preflight-bin'):os.kill(int(entry.name),signal.SIGTERM)
        except (OSError,PermissionError):pass
    time.sleep(1)
    idle()
    try:
        temporary=CONFIG.with_suffix('.toml.local-new');temporary.write_text(new);temporary.chmod(0o600);os.replace(temporary,CONFIG)
        new_binary=DEST.with_name('cc-connect.new');shutil.copy2(BINARY,new_binary);new_binary.chmod(0o755);os.replace(new_binary,DEST)
        subprocess.run(['systemctl','--user','restart','cc-connect'],check=True)
        time.sleep(3)
        subprocess.run(['systemctl','--user','is-active','--quiet','cc-connect'],check=True)
    except Exception:
        shutil.copy2(backup/'config.toml',CONFIG)
        temporary=DEST.with_name('cc-connect.rollback');shutil.copy2(backup/'cc-connect',temporary);os.replace(temporary,DEST)
        subprocess.run(['systemctl','--user','restart','cc-connect'],check=False)
        raise
    secret=ROOT/'workbench/input-secrets/local-windows/bridge.json';secret.parent.mkdir(parents=True,exist_ok=True)
    secret.write_text(json.dumps({'enabled':True,'url':'http://127.0.0.1:19810','token':token,'project':'daxiaojie-web'}));secret.chmod(0o600)
    print(json.dumps({'installed':True,'previous_pid':pid,'bridge_loopback_only':True,'existing_projects_preserved':True,'backup':str(backup)},ensure_ascii=False))
if __name__=='__main__':
    if sys.argv[1:]!=['install']:raise SystemExit('Usage: install_local_bridge.py install')
    install()
