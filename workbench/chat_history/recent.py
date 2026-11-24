"""Bounded, attributed message windows for scheduled analysis, over the shared index."""
import json

from .parsers import iso


def message_priority(record):
    if record['role']!='user':
        return 4
    text=record['text'].casefold()
    direct=any(word in text for word in ('提醒我','帮我记','记一下'))
    technical=any(word in text for word in ('8765','prompt','提示词','架构','聊天记录','模型网关','分页','模块化','接入','底层','客户端'))
    if technical and not direct:
        return 3
    if any(word in text for word in ('完成','已经','交了','做完','弄好','搞定','租好','取消','不去','改期','延期','暂缓','不用提醒')):
        return 0
    if direct or any(word in text for word in ('提醒','截止','面试','笔试','考试','提交','预约','报名','投递','通知')):
        return 1
    return 2


def recent(service, module, hours=48, max_chars=14000, until=None, source_ids=None, path_filter=None):
    service._validate(module, 1, 0)
    if type(hours) is not int or not 1 <= hours <= 720:
        raise ValueError('历史回看时间无效')
    if type(max_chars) is not int or max_chars < 2000:
        raise ValueError('历史文本预算至少为 2000 字符')
    end = service.clock() if until is None else until
    start = end - hours * 3600
    status = service.status(module)
    if source_ids is not None:
        source_ids = set(source_ids)
        status['sources'] = [s for s in status['sources'] if s['id'] in source_ids]
    records, conversations, internal = {}, {}, set()
    with service.connect() as db:
        rows = db.execute('''SELECT f.logical_id,f.path,f.metadata,f.source_id,
            m.event_id,m.role,substr(m.text,1,2200) AS text,length(m.text) AS chars,m.stamp,m.position
            FROM history_files f JOIN history_messages m ON m.file_id=f.id
            WHERE f.module=? AND m.kind='text' AND m.role IN ('user','assistant')
              AND m.stamp>=? AND m.stamp<=?
            ORDER BY m.stamp DESC,m.position DESC,f.logical_id,m.event_id,f.id''', (module,start,end))
        for row in rows:
            if source_ids is not None and row['source_id'] not in source_ids:
                continue
            if path_filter is not None and not path_filter(row['path']):
                continue
            key = (row['logical_id'],row['event_id'])
            meta = json.loads(row['metadata'])
            # Desktop approval assessments embed whole transcripts as machine
            # input. They are not fresh statements made by the owner.
            if meta.get('title')=='Guardian review' and meta.get('first_user','').startswith('The following is the Codex agent history'):
                internal.add(key)
                continue
            if key not in records:
                records[key] = {'session_id':row['logical_id'],'event_id':row['event_id'],
                                'at':iso(row['stamp']),'role':row['role'],'text':row['text'],
                                'truncated':row['chars']>2200,'_stamp':row['stamp'],'_position':row['position']}
                if row['chars'] > 2200:
                    records[key]['text'] += '\n[此消息已截短，不能据此推断全文。]'
            conversation = conversations.setdefault(row['logical_id'], {'project':meta.get('project',''),
                'actors':[],'locations':[]})
            if meta.get('role') not in conversation['actors']:
                conversation['actors'].append(meta.get('role'))
            location = {'source_id':row['source_id'],'environment':meta['environment'],'path':row['path']}
            if location not in conversation['locations']:
                conversation['locations'].append(location)
    ready = any(s['state'] in ('ready','partial') for s in status['sources'])
    payload = {'module':module,'ok':ready and not bool(status['error']),
               'window_start':iso(start),'window_end':iso(end),'indexed_at':status['updated_at'],
               'coverage_note':status['coverage_note'], 'sources':status['sources'],
               'coverage_complete':bool(status['sources']) and all(s['state']=='ready' for s in status['sources']),
               'matched_messages':len(records),'included_messages':0,'omitted_messages':len(records),
               'excluded_internal_messages':len(internal),
               'truncated_messages':0,'selection':'预算内优先用户进展反馈和待办，其次其他用户消息及助手回复；系统配置讨论靠后。按消息原始时间筛选，无关键词硬过滤。',
               'conversations':{},'messages':[]}
    if status['error']:
        payload['error'] = status['error']
    elif not ready:
        payload['error'] = '当前模块没有可读取的来源；缓存内容可能过期，不能当作当前完整状态。'

    def encoded():
        return json.dumps(payload,ensure_ascii=False,separators=(',',':'))

    if len(encoded()) > max_chars:
        raise ValueError('来源覆盖信息超过历史文本预算，无法生成可靠的历史窗口')
    # User feedback (including short completions without keywords) must take
    # priority over long assistant suggestions. Neither becomes fresh authorization.
    ordered = sorted(records.values(),key=lambda r:(message_priority(r),-r['_stamp'],-r['_position'],r['event_id']))
    for record in ordered:
        item = {k:v for k,v in record.items() if not k.startswith('_')}
        sid = item['session_id']
        first = sid not in payload['conversations']
        if first:
            payload['conversations'][sid] = conversations[sid]
        payload['messages'].append(item)
        payload['included_messages'] += 1
        payload['omitted_messages'] -= 1
        payload['truncated_messages'] += int(item['truncated'])
        if len(encoded()) > max_chars:
            payload['messages'].pop()
            payload['included_messages'] -= 1
            payload['omitted_messages'] += 1
            payload['truncated_messages'] -= int(item['truncated'])
            if first:
                del payload['conversations'][sid]
    order = {(r['session_id'],r['event_id']):(r['_stamp'],r['_position'],r['event_id']) for r in records.values()}
    payload['messages'].sort(key=lambda r:order[(r['session_id'],r['event_id'])])
    return payload | {'text':encoded()}
