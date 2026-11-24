"""Read-only transport implementations; records retain original provenance."""
from __future__ import annotations

import datetime as dt
import fnmatch
import json
import os
from pathlib import Path
import shlex
import sqlite3
import subprocess
import sys
import time
import platform

from ..settings import TZ, now, parse_time
from .contracts import InputError, record, digest
from .parsers import detect, parse_document, TEXT_SUFFIXES
from .credentials import SecretStore


def environment_for(path):
    value=str(path).lower()
    if value.startswith(('\\\\wsl.localhost\\','\\\\wsl$\\')): return 'wsl'
    if os.name=='nt': return 'windows'
    if value.startswith('/mnt/c/users/'): return 'windows'
    return 'wsl' if os.environ.get('WSL_DISTRO_NAME') or 'microsoft' in platform.release().lower() else 'local'


def history_sources(repo):
    from chat_history.sources import Source, discover
    sources = {s.id:s for s in discover(repo.store.path.parent)}
    for source in repo.list():
        if source['spec']['connector'] != 'local.files' or not source.get('binding'): continue
        parser = source['spec']['parser']
        path = Path(source['binding']['path'])
        if parser == 'auto' and path.exists():
            try: parser=detect(path)
            except (OSError,ValueError): continue
        if parser not in ('codex','claude','fish'): continue
        native = Source('claude' if parser == 'claude' else 'codex',parser,path,
                        environment_for(path),source['spec']['name'])
        sources[native.id] = native
    return list(sources.values())


class ReadContext:
    def __init__(self, repo, *, cutoff=None, preview=False, timeout=45, limit=300):
        self.repo, self.preview = repo, preview
        self.cutoff = cutoff or dt.datetime.now(TZ)
        self.deadline = time.monotonic()+timeout
        self.limit = limit
        self.connections = {c['id']:c for c in repo.connections()}

    def connection(self, identity):
        return self.connections.get(identity)

    def check(self):
        if time.monotonic() >= self.deadline: raise InputError('本次读取已超时','DEADLINE_EXCEEDED',408)

    def seconds(self):
        self.check()
        return max(1,self.deadline-time.monotonic())


class FilesConnector:
    def read(self, source, ctx):
        binding = source.get('binding') or {}
        path = Path(binding.get('path',''))
        if not binding or not path.exists(): raise InputError('文件或目录不可访问，请重新绑定位置','SOURCE_UNAVAILABLE')
        spec = source['spec']
        parser = spec['parser']
        if parser == 'auto': parser = detect(path)
        if parser in ('codex','claude','fish'):
            if spec['selection']['mode'] != 'window':
                raise InputError('识别为聊天记录，请将读取范围改为最近一段时间','INVALID_SOURCE')
            return self._history(source,ctx,path,parser)
        from contextlib import closing
        records,warnings=[],[]
        def matches_name(name,pattern):
            return fnmatch.fnmatchcase(name,pattern) or (pattern.startswith('**/') and fnmatch.fnmatchcase(name,pattern[3:]))
        def candidates():
            if path.is_file():
                yield path;return
            resolved=path.resolve()
            for folder,dirs,names in os.walk(path,followlinks=False,onerror=lambda e:warnings.append('子目录无法读取：'+str(e.filename))):
                ctx.check()
                if not spec['selection']['recursive']: dirs[:]=[]
                else:
                    kept=[]
                    for name in sorted(dirs):
                        directory=Path(folder)/name
                        relative=directory.relative_to(path).as_posix()+'/_'
                        try:
                            if directory.resolve().is_relative_to(resolved) and not any(matches_name(relative,p) for p in spec['selection']['exclude']):kept.append(name)
                        except OSError:warnings.append('子目录不可访问：'+str(directory))
                    dirs[:]=kept
                for name in sorted(names):yield Path(folder)/name
        cache = ctx.repo.store.path.parent / 'input-cache'
        cache.mkdir(exist_ok=True)
        db = sqlite3.connect(cache/'files.sqlite3',timeout=15)
        try:
            db.execute('CREATE TABLE IF NOT EXISTS texts(path TEXT,parser TEXT,version TEXT,text TEXT,PRIMARY KEY(path,parser))')
            seen=0
            for file in candidates():
                ctx.check()
                seen+=1
                if seen>10000:
                    warnings.append('目录遍历达到 10000 项上限，部分文件未检查');break
                if not file.is_file(): continue
                if path.is_dir() and not file.resolve().is_relative_to(path.resolve()): continue
                name = file.relative_to(path).as_posix() if path.is_dir() else file.name
                selected = spec['selection']
                def matches(pattern): return fnmatch.fnmatchcase(name,pattern) or (pattern.startswith('**/') and fnmatch.fnmatchcase(name,pattern[3:]))
                if selected['include'] and not any(matches(p) for p in selected['include']): continue
                if any(matches(p) for p in selected['exclude']): continue
                if file.suffix.lower() not in TEXT_SUFFIXES:
                    warnings.append('未支持的文件格式：'+name);continue
                stat = file.stat()
                if stat.st_size>2*1024*1024:
                    warnings.append('文件超过 2MB 读取上限：'+name);continue
                version = digest([stat.st_size,stat.st_mtime_ns,stat.st_ino])
                effective = detect(file) if spec['parser']=='auto' else parser
                if effective in ('codex','claude','fish'):
                    if spec['selection']['mode'] != 'window':
                        warnings.append('发现聊天文件但未设置消息时间窗口：'+name);continue
                    chat_rows,chat_warnings,_=self._history(source,ctx,file,effective)
                    records.extend(chat_rows);warnings.extend(chat_warnings)
                    if len(records)>=ctx.limit:
                        warnings.append('记录数量达到本次上限');break
                    continue
                old = db.execute('SELECT version,text FROM texts WHERE path=? AND parser=?',(str(file.resolve()),effective)).fetchone()
                try:
                    if old and old[0]==version: text=old[1]
                    else:
                        text=parse_document(file.read_bytes(),effective)
                        if not ctx.preview:
                            db.execute('INSERT OR REPLACE INTO texts VALUES(?,?,?,?)',(str(file.resolve()),effective,version,text))
                            db.commit()
                except (ValueError,UnicodeError) as exc:
                    warnings.append(name+'：解析失败');continue
                updated=dt.datetime.fromtimestamp(stat.st_mtime,TZ).isoformat(timespec='seconds')
                records.append(record(source,str(file.resolve()),text,updated_at=updated,locator=str(file),identity_quality='strong',canonical_id=digest(['file',str(file.resolve()),version])))
                if len(records)>=ctx.limit:
                    warnings.append('文件数量达到本次上限，剩余内容未纳入');break
        finally:
            db.close()
        if path.is_file() and not records:
            raise InputError('未取得该文件的有效正文；请核对文件格式和筛选范围','UNSUPPORTED_FORMAT')
        return records,warnings,{'parser':parser,'cache':'text-cache'}

    def _history(self,source,ctx,path,parser):
        from chat_history import HistoryService
        from chat_history.sources import Source
        import tempfile
        native=Source('claude' if parser=='claude' else 'codex',parser,path,
                      environment_for(path),source['spec']['name'])
        temporary=tempfile.TemporaryDirectory(prefix='input-preview-') if ctx.preview else None
        base=Path(temporary.name) if temporary else ctx.repo.store.path.parent
        cached=ctx.repo.store.path.parent/'chat-history.sqlite3'
        if temporary and cached.is_file():
            from contextlib import closing
            with closing(sqlite3.connect(cached.as_uri()+'?mode=ro',uri=True)) as original, closing(sqlite3.connect(base/'chat-history.sqlite3')) as target:
                original.backup(target)
        service=HistoryService(base,sources=[native] if temporary else history_sources(ctx.repo))
        try:
            selection=source['spec']['selection']
            def allowed(value):
                file=Path(value)
                if not file.is_file(): return False
                try: relative=file.relative_to(path) if path.is_dir() else Path(file.name)
                except ValueError: return False
                if not selection['recursive'] and len(relative.parts)>1: return False
                name=relative.as_posix()
                def matches(pattern): return fnmatch.fnmatchcase(name,pattern) or (pattern.startswith('**/') and fnmatch.fnmatchcase(name,pattern[3:]))
                return (not selection['include'] or any(matches(p) for p in selection['include'])) and not any(matches(p) for p in selection['exclude'])
            service.refresh(sources=[native],prune=False,deadline=ctx.deadline,path_filter=allowed)
            result=service.recent(native.module,hours=source['spec']['selection']['lookback_hours'],
                                  max_chars=40000,until=ctx.cutoff.timestamp(),source_ids={native.id},path_filter=allowed if parser!='fish' else None)
            if not result['ok']: raise InputError('聊天来源不可访问或索引不完整','SOURCE_UNAVAILABLE')
            records=[]
            for message in result['messages']:
                conversation=result['conversations'].get(message['session_id'],{})
                locations=conversation.get('locations',[])
                row=record(source,message['event_id'],message['text'],kind='message',role=message['role'],
                    event_at=message['at'],locator=locations[0]['path'] if locations else str(path),
                    canonical_id=native.module+':'+message['session_id']+':'+message['event_id'])
                row['truncated']=bool(message.get('truncated'))
                records.append(row)
            warnings=[]
            if not result['coverage_complete']: warnings.append('聊天索引只有部分来源可读')
            if result['omitted_messages']: warnings.append(f"文本预算省略 {result['omitted_messages']} 条聊天消息")
            return records,warnings,{'parser':parser,'cache':'message-index','omitted_records':result['omitted_messages']}
        finally:
            service.close()
            if temporary: temporary.cleanup()


class InternalConnector:
    def read(self,source,ctx):
        collection=source['spec']['resource']['collection']
        tables={'items':('items','updated_at'),'reminders':('reminders','updated_at'),
                'progress':('progress_events','observed_at'),'conversations':('conversation_messages','created_at')}
        rows=[];extra_warnings=[]
        with ctx.repo.store.connect() as db:
            if collection in tables:
                table,order=tables[collection]
                clauses=[];values=[]
                columns={r[1] for r in db.execute(f'PRAGMA table_info({table})')}
                for condition in source['spec']['selection'].get('filters',[]):
                    field=condition['field']
                    if field not in columns: continue  # Reported as missing by the coordinator.
                    if condition['op']=='in':
                        clauses.append('CAST("'+field+'" AS TEXT) IN ('+','.join('?' for _ in condition['value'])+')');values.extend(condition['value'])
                    else:
                        clauses.append('CAST("'+field+'" AS TEXT) '+('=' if condition['op']=='eq' else '<>')+' ?');values.append(condition['value'])
                where=' WHERE '+' AND '.join(clauses) if clauses else ''
                rows=[dict(r) for r in db.execute(f'SELECT * FROM {table}'+where+f' ORDER BY {order} DESC LIMIT ?', (*values,ctx.limit+1))]
            elif collection=='executions':
                from ..execution.service import ExecutionService
                result=ExecutionService(ctx.repo.store).list(limit=min(200,ctx.limit))
                rows=result['records']
                if result['total']>len(rows): extra_warnings.append('只纳入最近的执行结果，历史结果有遗漏')
                for row in rows:
                    verified=db.execute('SELECT verification FROM runtime_runs WHERE id=?',(row['id'],)).fetchone()
                    row['verification']=verified['verification'] if verified else 'not_verified'
            elif collection=='memory':
                memory_path=Path(os.environ.get('FISH_DATA',ctx.repo.store.path.parent.parent/'companion/data'))/'memory.json'
                if memory_path.exists():
                    data=json.loads(memory_path.read_text(encoding='utf-8'))
                    rows=[r for r in data.get('entries',[]) if isinstance(r,dict)]
                    if data.get('notes'): rows.insert(0,{'id':'notes','text':data['notes']})
        warnings=['记录达到本次读取上限，可能有遗漏'] if len(rows)>ctx.limit else []
        warnings.extend(extra_warnings)
        result=[]
        for row in rows[:ctx.limit]:
            ctx.check()
            identity=row.get('item_id') if collection=='items' else row.get('id') or digest(row)
            event=row.get('observed_at') if collection=='progress' else row.get('created_at') if collection=='conversations' else None
            projections={
                'items':('item_id','title','status','deadline','notify_at','progress_at','progress_note','not_before'),
                'reminders':('id','item_id','title','status','notify_at','resource_type','resource_id'),
                'progress':('id','item_id','action','new_status','evidence','observed_at','origin'),
                'executions':('id','task_id','title','status','summary','error','verification','outcome_label','started_at','finished_at'),
            }
            fields={k:row[k] for k in projections[collection] if k in row} if collection in projections else row
            item=record(source,identity,row.get('text') or json.dumps(fields,ensure_ascii=False),
                        kind={'conversations':'message','progress':'progress','items':'item','reminders':'reminder','executions':'execution_result'}.get(collection,'document'),
                        role=row.get('role','system'),event_at=event,updated_at=row.get('updated_at') or row.get('finished_at'),
                        locator='dafeiyu:'+collection+':'+str(identity),fields=fields)
            result.append(item)
        if source.get('mandatory') and collection in ('items','reminders','progress'):
            # Authoritative state is a table snapshot, not dozens of repeated
            # provenance envelopes competing with each other for the model budget.
            snapshot=record(source,'snapshot:'+collection,json.dumps([r['fields'] for r in result],ensure_ascii=False),
                kind='document',role='system',locator='dafeiyu:'+collection,
                fields={'collection':collection,'row_count':len(result)})
            return [snapshot],warnings,{'cache':'direct-db','parser':'internal','rows_read':len(result)}
        return result,warnings,{'cache':'direct-db','parser':'internal'}


class MailConnector:
    def read(self,source,ctx):
        connection=ctx.connection((source.get('binding') or {}).get('connection_id'))
        if not connection: raise InputError('邮箱尚未连接','AUTH_REQUIRED')
        config=dict(connection['config'])
        config.update(SecretStore(ctx.repo.store.path.parent).read(connection['id']))
        config.update(mailbox=source['spec']['resource']['mailbox'],
            since=(ctx.cutoff-dt.timedelta(hours=source['spec']['selection']['lookback_hours'])).isoformat(),
            until=ctx.cutoff.isoformat(),limit=min(100,ctx.limit),timeout_seconds=max(1,ctx.seconds()-2))
        script=Path(__file__).with_name('imap_worker.py')
        if config.get('transport')=='wsl':
            from core import wsl
            argv=wsl.shell('exec python3 -c '+shlex.quote(script.read_text(encoding='utf-8')))
        else:
            argv=[sys.executable,str(script)]
        try:
            proc=subprocess.run(argv,input=json.dumps(config),capture_output=True,text=True,encoding='utf-8',
                timeout=ctx.seconds(),creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
            response=json.loads(proc.stdout)
        except (ValueError,subprocess.TimeoutExpired,OSError):
            raise InputError('邮箱连接未完成，请核对授权与网络','SOURCE_UNAVAILABLE') from None
        if not response.get('ok'): raise InputError(response.get('error') or '邮箱读取失败','AUTH_REQUIRED')
        data=response['data']
        result=[]
        for mail in data['emails']:
            item=record(source,mail['id'],f"主题：{mail['subject']}\n发件人：{mail['from']}\n正文：{mail['body']}",
                        kind='mail',role='external',event_at=mail['at'],locator='mail:'+mail['id'],canonical_id='mail:'+mail['id'])
            item['truncated']=mail['truncated']
            if not ctx.preview and len(item['text'])>2200:
                item['text']=item['text'][:2200]+'\n[邮件正文已截短，可在来源预览中查看更多]'
                item['truncated']=True
            result.append(item)
        return result,([] if data['complete'] else ['邮件数量达到读取上限，不能认定已读完全部邮件']),{'parser':'mail','cache':'remote'}
