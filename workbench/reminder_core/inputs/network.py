"""Bounded external resource readers, independent of chat tool wrappers."""
import json
import shlex

from .contracts import InputError, record, digest
from .selectors import matches_fields


class WebConnector:
    def read(self,source,ctx):
        spec=source['spec'];resource=spec['resource']
        if spec['connector']=='web.page':
            from ..web_fetcher import PublicWebFetcher
            page=PublicWebFetcher(timeout=min(20,ctx.seconds())).fetch(resource['url'])
            row=record(source,page['final_url'],page['text'],role='external',locator=page['final_url'])
            row['truncated']=len(page['text'])>=14000
            return [row],(['网页正文达到读取上限'] if row['truncated'] else []),{'cache':'remote','parser':'text'}
        from ..web_search import search_public
        connection=ctx.connection((source.get('binding') or {}).get('connection_id'))
        if not connection: raise InputError('请连接本机搜索组件','AUTH_REQUIRED')
        result=search_public(dict(query=resource['query'],count=resource['count'],site=resource.get('site') or None,freshness=None),
            module_path=connection['config'].get('module_path') or None,budget_seconds=ctx.seconds())
        records=[record(source,item['url'],json.dumps(item,ensure_ascii=False),role='external',locator=item['url']) for item in result['results']]
        return records,['搜索结果仅为有限标题和摘要，不能据此判断全网没有信息'],{'cache':'remote','parser':'search'}


class FeishuConnector:
    def read(self,source,ctx):
        connection=ctx.connection((source.get('binding') or {}).get('connection_id'))
        if not connection: raise InputError('飞书尚未连接','AUTH_REQUIRED')
        resource=source['spec']['resource'];kind=source['spec']['connector']
        warnings=[];rows=[];locators=[]
        filters=source['spec']['selection'].get('filters',[])
        missing=set()
        def selected_count(items): return sum(matches_fields(r,filters,missing) for r in items)
        config=connection['config']
        def cli(command):
            import feishu
            data,proc=feishu.run_json(command,timeout=min(120,ctx.seconds()))
            if proc.returncode or not data.get('ok'): raise InputError('飞书资源读取失败，请核对登录、权限和资源标识','SOURCE_UNAVAILABLE')
            return data.get('data') or {}
        def mcp(name,args):
            from .. import mcp_client
            result=mcp_client.call_tool(config.get('endpoint') or mcp_client.FEISHU,name,args,timeout=min(30,ctx.seconds()),raw=True)
            if not result.get('ok'): raise InputError('飞书接口不可用或资源未授权','SOURCE_UNAVAILABLE')
            return result.get('data') or {}
        if kind=='feishu.sheets':
            import feishu
            payload=cli('lark-cli sheets +csv-get --as user --json --spreadsheet-token '+shlex.quote(resource['spreadsheet_token'])+' --sheet-id '+shlex.quote(resource['sheet_id']))
            raw=payload.get('annotated_csv')
            if not isinstance(raw,str): raise InputError('表格接口缺少结构化正文','SOURCE_UNAVAILABLE')
            annotated=feishu.parse_annotated(raw)
            if annotated:
                headers=annotated[0]['cells']
                for row in annotated[1:]:
                    rows.append({(name or '列'+str(i+1)):row['cells'][i] if i<len(row['cells']) else '' for i,name in enumerate(headers)})
                    locators.append('feishu:sheet:'+resource['spreadsheet_token']+':'+resource['sheet_id']+':row:'+str(row['row']))
        elif kind=='feishu.bitable':
            token=None
            for _ in range(20):
                ctx.check()
                args={'path':{'app_token':resource['app_token'],'table_id':resource['table_id']},
                      'data':{'automatic_fields':True},'params':{'page_size':50}}
                if token: args['params']['page_token']=token
                if resource.get('view_id'): args['data']['view_id']=resource['view_id']
                payload=mcp('bitable_v1_appTableRecord_search',args)
                # The MCP envelope can contain the original API's data wrapper.
                if isinstance(payload,dict) and isinstance(payload.get('data'),dict): payload=payload['data']
                rows.extend(payload.get('items') or [])
                if not payload.get('has_more'): break
                token=payload.get('page_token')
                if not token: warnings.append('多维表格分页信息缺失，内容未读全');break
                if selected_count(rows)>=ctx.limit: warnings.append('多维表格达到读取上限，内容未读全');break
            else: warnings.append('多维表格分页达到上限')
        elif kind=='feishu.document':
            payload=mcp('docx_v1_document_rawContent',{'path':{'document_id':resource['document_id']}})
            if isinstance(payload.get('data'),dict): payload=payload['data']
            text=payload.get('content')
            if not isinstance(text,str): raise InputError('文档没有可读取的正文','SOURCE_UNAVAILABLE')
            return [record(source,resource['document_id'],text,role='external',locator='feishu:document:'+resource['document_id'])],[],{'cache':'remote','parser':'text'}
        elif kind=='feishu.tasks':
            token=None
            for _ in range(20):
                command='lark-cli task tasks list --as user --json --page-size 100'
                if token: command+=' --page-token '+shlex.quote(token)
                payload=cli(command);rows.extend(payload.get('items') or [])
                if not payload.get('has_more'): break
                token=payload.get('page_token')
                if not token: warnings.append('任务分页信息缺失');break
                if selected_count(rows)>=ctx.limit: warnings.append('任务数量达到读取上限');break
            else: warnings.append('任务分页达到上限')
        elif kind=='feishu.calendar':
            import datetime as dt
            end=ctx.cutoff+dt.timedelta(hours=resource['horizon_hours'])
            payload=cli('lark-cli calendar +agenda --as user --json --calendar-id '+shlex.quote(resource['calendar_id'])+
                ' --start '+shlex.quote(ctx.cutoff.isoformat())+' --end '+shlex.quote(end.isoformat()))
            rows=payload if isinstance(payload,list) else payload.get('items') or payload.get('events') or []
            if isinstance(payload,dict) and payload.get('has_more'): warnings.append('日历接口还有未读取分页')
        rows_read=len(rows)
        selected=[(row,locators[i] if i<len(locators) else None) for i,row in enumerate(rows) if matches_fields(row,filters,missing)]
        rows=[r for r,_ in selected]
        locators=[loc for _,loc in selected]
        omitted=max(0,len(rows)-ctx.limit)
        if omitted: warnings.append('记录超过本次读取上限')
        if missing: warnings.append('部分记录缺少筛选字段：'+'、'.join(sorted(missing)))
        records=[];identities=set()
        keys=[x.strip() for x in str(resource.get('key_columns','')).split(',') if x.strip()]
        for i,row in enumerate(rows[:ctx.limit]):
            ctx.check()
            strong=row.get('record_id') or row.get('guid') or row.get('event_id')
            if keys and all(k in row for k in keys): strong=digest([row[k] for k in keys])
            if strong and strong in identities:
                warnings.append('发现重复业务键，该记录按弱身份处理');strong=None
            if strong: identities.add(strong)
            locator=locators[i] if i<len(locators) and locators[i] else 'feishu:'+kind+':'+str(strong or i+1)
            records.append(record(source,strong or digest([row,i]),json.dumps(row,ensure_ascii=False),kind='table_row',
                role='external',locator=locator,fields=row,identity_quality='strong' if strong else 'snapshot_only',
                canonical_id=digest([kind,resource,str(strong)]) if strong else None))
        if kind=='feishu.sheets' and any(r['identity_quality']!='strong' for r in records):
            warnings.append('电子表格行号用于定位；没有唯一业务键时不能确认跨插行的记录身份')
        return records,list(dict.fromkeys(warnings)),{'cache':'remote','parser':'table','rows_read':rows_read,'omitted_records':omitted}
