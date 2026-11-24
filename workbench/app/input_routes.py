"""Inspection input routes, behind the workbench's existing auth and CSRF boundary."""
import re

from reminder_core.inputs.contracts import InputError


def handle(handler,path,body=None):
    service=handler.server.application.inputs
    suffix=path.removeprefix('/api/inspection/')
    try:
        if body is None:
            if suffix in ('sources','inputs'):
                return handler.reply(200,service.state())
            if suffix=='connectors': return handler.reply(200,{'items':service.state()['connectors']})
            if suffix=='connections': return handler.reply(200,{'items':service.repo.connections()})
            if suffix=='export': return handler.reply(200,service.export())
            if suffix.startswith('operations/'):
                return handler.reply(200,service.repo.operation(suffix.split('/')[-1]))
            match=re.fullmatch(r'runs/([A-Za-z0-9_-]+)/inputs',suffix)
            if match:
                bundle=service.repo.bundle(match[1])
                return handler.reply(200 if bundle else 404,bundle or {'error':'该轮没有保存统一输入材料'})
            match=re.fullmatch(r'runs/([A-Za-z0-9_-]+)/evidence/([a-f0-9]{32})',suffix)
            if match:
                bundle=service.repo.bundle(match[1]) or {}
                evidence=next((r for r in bundle.get('evidence',[])+bundle.get('reference',[]) if r['evidence_id']==match[2]),None)
                return handler.reply(200 if evidence else 404,evidence or {'error':'本轮证据不存在'})
            match=re.fullmatch(r'sources/([A-Za-z0-9_-]+)',suffix)
            if match:
                source=service.repo.get(match[1])
                return handler.reply(200 if source else 404,source or {'error':'来源不存在'})
        else:
            if suffix=='sources': return handler.reply(201,{'source':service.save_source(body)})
            if suffix=='connections': return handler.reply(200,{'connection':service.connection(body)})
            if suffix=='import': return handler.reply(200,service.import_profile(body))
            if suffix=='previews': return handler.reply(202,service.start_operation('preview',body))
            match=re.fullmatch(r'sources/([A-Za-z0-9_-]+)/(update|archive|probe|refresh)',suffix)
            if match:
                identity,action=match.groups()
                if action=='update': return handler.reply(200,{'source':service.save_source(body,identity)})
                if action=='archive': return handler.reply(200,service.repo.archive(identity,body.get('expected_revision')))
                return handler.reply(202,service.start_operation(action,body,identity))
        return handler.reply(404,{'error':'数据输入接口不存在'})
    except InputError as exc:
        return handler.reply(exc.status,{'error':str(exc),'code':exc.code})
