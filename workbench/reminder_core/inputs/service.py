"""Product operations: sources, connections, previews and portable profiles."""
from __future__ import annotations

import copy
import datetime as dt
import json
import os
from pathlib import Path
import re
import threading
import uuid

from ..settings import now, parse_time
from .contracts import CONNECTORS, PARSER_NAMES, InputError, validate_spec, validate_binding
from .repository import InputRepository
from .credentials import SecretStore
from .coordinator import Coordinator


class InputService:
    def __init__(self,store):
        self.repo=InputRepository(store)
        self.coordinator=Coordinator(self.repo)
        self._slots=threading.BoundedSemaphore(2)

    def state(self):
        sources=self.repo.list()
        with self.repo.store.connect() as db:
            rows=db.execute('SELECT payload FROM input_bundles ORDER BY created_at DESC LIMIT 1').fetchone()
        latest={r['source_id']:r for r in json.loads(rows[0])['receipts']} if rows else {}
        for source in sources:
            receipt=latest.get(source['id'])
            source['last_read']=receipt if receipt and receipt['source_revision']==source['revision'] else None
        return dict(sources=sources,connections=self.repo.connections(),connectors=[dict(id=k,**v) for k,v in CONNECTORS.items()],
                    parser_names=PARSER_NAMES,machine=self.repo.machine)

    def save_source(self,body,identity=None):
        allowed={'spec','binding','expected_revision','request_key'}
        if not isinstance(body,dict) or set(body)-allowed: raise InputError('来源请求包含未知字段')
        spec=body.get('spec')
        return self.repo.save(spec,body.get('binding'),identity,body.get('expected_revision'),body.get('request_key'))

    def connection(self,body):
        if not isinstance(body,dict) or set(body)-{'id','kind','name','config','password','request_key'}: raise InputError('连接配置包含未知字段')
        kind=body.get('kind');name=body.get('name','');config=copy.deepcopy(body.get('config') or {})
        if kind not in ('imap','feishu','search') or not isinstance(name,str) or not 1<=len(name.strip())<=120 or not isinstance(config,dict):
            raise InputError('连接类型或名称无效')
        identity=body.get('id') or uuid.uuid4().hex
        if not isinstance(identity,str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,120}',identity): raise InputError('连接编号无效')
        old=self.repo.connection(identity)
        if old and old['kind']!=kind: raise InputError('现有连接不能更换类型，请新建连接')
        if kind=='imap':
            if set(config)-{'host','port','username','transport'}: raise InputError('邮箱连接包含未知字段')
            if not isinstance(config.get('host'),str) or not re.fullmatch(r'[A-Za-z0-9.-]{1,253}',config['host']): raise InputError('请填写 IMAP 服务器')
            config.setdefault('port',993);config.setdefault('transport','local')
            if type(config['port']) is not int or not 1<=config['port']<=65535: raise InputError('邮箱端口无效')
            if config['transport'] not in ('local','wsl'): raise InputError('邮箱运行环境无效')
            if not isinstance(config.get('username'),str) or not 1<=len(config['username'])<=320: raise InputError('请填写邮箱账号')
            password=body.get('password')
            if password is not None:
                if not isinstance(password,str) or not 1<=len(password)<=2000: raise InputError('邮箱授权码无效')
                SecretStore(self.repo.store.path.parent).write(identity,{'password':password})
            elif not SecretStore(self.repo.store.path.parent).read(identity):
                raise InputError('新邮箱连接需要填写授权码')
        elif kind=='feishu':
            if set(config)-{'endpoint'}: raise InputError('飞书连接包含未知字段')
            if config.get('endpoint'):
                from urllib.parse import urlsplit
                url=urlsplit(config['endpoint'])
                if url.scheme not in ('http','https') or not url.hostname or url.username or url.password: raise InputError('飞书 MCP 地址格式无效')
            config['transport']='lark'
        else:
            if set(config)-{'module_path'}: raise InputError('搜索连接包含未知字段')
            if config.get('module_path') and not Path(config['module_path']).is_absolute(): raise InputError('搜索组件路径需要是绝对路径')
        return self.repo.save_connection(identity,kind,name.strip(),config)

    def export(self):
        return dict(schema_version=2,sources=[{'id':s['id'],'spec':s['spec']} for s in self.repo.list() if not s['mandatory']])

    def import_profile(self,body):
        profile=body.get('profile')
        if not isinstance(profile,dict) or set(profile)-{'schema_version','sources'} or profile.get('schema_version')!=2 or not isinstance(profile.get('sources'),list) or len(profile['sources'])>100:
            raise InputError('配置文件格式无效，最多导入 100 个来源')
        prepared=[];ids=set()
        for item in profile['sources']:
            if not isinstance(item,dict) or set(item)!={'id','spec'} or not isinstance(item['id'],str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}',item['id']):
                raise InputError('配置中的来源编号无效')
            if item['id'] in ids: raise InputError('导入配置包含重复来源编号')
            ids.add(item['id']);prepared.append((item['id'],validate_spec(item['spec'])))
        created=[];updated=[];skipped=[];stamp=now()
        with self.repo.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            for identity,spec in prepared:
                old=db.execute('SELECT revision,mandatory FROM input_sources WHERE id=?',(identity,)).fetchone()
                if old and old['mandatory']: skipped.append(identity);continue
                encoded=json.dumps(spec,ensure_ascii=False)
                if old:
                    revision=old['revision']+1
                    db.execute('UPDATE input_sources SET spec=?,revision=?,archived=0,updated_at=? WHERE id=?',(encoded,revision,stamp,identity))
                    db.execute('DELETE FROM input_bindings WHERE source_id=? AND machine=?',(identity,self.repo.machine))
                    updated.append(identity)
                else:
                    revision=1
                    db.execute('INSERT INTO input_sources VALUES(?,?,1,0,0,?,?)',(identity,encoded,stamp,stamp))
                    created.append(identity)
                db.execute('INSERT INTO input_versions VALUES(?,?,?,?)',(identity,revision,encoded,stamp))
        return dict(created=created,updated=updated,skipped=skipped,message='来源规则已导入，请重新绑定本机位置与账号。')

    def start_operation(self,kind,body,identity=None):
        if kind not in ('preview','probe','refresh'): raise InputError('操作类型无效')
        if not isinstance(body,dict) or set(body)-{'request_key','source_id','source_revision','draft','binding','limit'}: raise InputError('操作请求包含未知字段')
        identity=identity or body.get('source_id')
        if identity and 'draft' in body: raise InputError('保存来源与临时配置只能选择一种')
        source=self.repo.get(identity) if identity else None
        if identity and source is None: raise InputError('来源不存在','NOT_FOUND',404)
        if source:
            if body.get('source_revision') != source['revision']: raise InputError('来源已修改，请刷新','REVISION_CONFLICT',409)
        else:
            spec=validate_spec(body.get('draft'))
            source=dict(id='temporary',revision=1,spec=spec,binding=validate_binding(body.get('binding',{}),spec),state='ready')
        limit=body.get('limit',30)
        if type(limit) is not int or not 1<=limit<=100: raise InputError('预览数量应为 1–100')
        operation,fresh=self.repo.begin_operation(body.get('request_key'),kind,dict(body,source_id=source['id'],source_revision=source['revision']))
        if not fresh: return dict(operation_id=operation)
        if not self._slots.acquire(blocking=False):
            self.repo.finish_operation(operation,error='已有两个来源操作在进行，请稍后再试')
            return dict(operation_id=operation)
        def run():
            try:
                self.repo.finish_operation(operation,running=True)
                records,receipt=self.coordinator.read(source,preview=kind!='refresh',limit=limit,max_chars=14000)
                if not receipt['ok']: raise InputError(receipt.get('error','读取失败'))
                result={'records':records if kind!='probe' else [],'receipt':receipt}
                self.repo.finish_operation(operation,result=result)
            except Exception as exc:
                self.repo.finish_operation(operation,error=str(exc))
            finally:
                self._slots.release()
        threading.Thread(target=run,daemon=True,name='inspection-input-'+kind).start()
        return dict(operation_id=operation)

    def delivery_checks(self,config):
        """Inspect actual reminder destinations, independently of selected evidence."""
        import feishu
        connection=next((c for c in self.repo.connections() if c['kind']=='feishu'),None)
        if not connection: return {'ok':False,'errors':['飞书提醒目标尚未连接，本轮只保存分析。']}
        results=[]
        for kind,resource in [('feishu.tasks',{}),('feishu.calendar',{'calendar_id':feishu.CALENDAR_ID,'horizon_hours':config['horizon_hours']})]:
            spec=validate_spec(dict(name='提醒前核对',connector=kind,resource=resource,selection={'mode':'current'},purpose='reference'))
            source=dict(id='delivery-'+kind,revision=1,spec=spec,binding={'connection_id':connection['id']},state='ready')
            _,receipt=self.coordinator.read(source,limit=2000,max_chars=200000,timeout=120)
            results.append(receipt)
        return {'ok':all(r['ok'] and not r['warnings'] for r in results),'receipts':results}
