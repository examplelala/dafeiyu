"""Explicit window notification authorization; shared durable outbox only."""
import datetime as dt
import json
import re
from core.contracts import MessageIntent
from core.infrastructure.messaging_repository import SqliteMessages


def summary(text):
    text = re.sub(r'```[^\n]*\n?', '', text).replace('```','')
    text = re.sub(r'!\[([^\]]*)\]\([^)]*\)',r'\1',text)
    text = re.sub(r'\[([^\]]+)\]\([^)]*\)',r'\1',text)
    text = re.sub(r'(?m)^\s{0,3}(?:#{1,6}\s+|>\s*)','',text)
    text = re.sub(r'[*_`~]','',text)
    text = re.sub(r'<[^>]*>','',text)
    return text.strip()[:500]


def publish(service, identity, turn_id=None, urgent=False, automatic=False):
    if not isinstance(urgent,bool):raise ValueError('紧急标记必须是布尔值')
    from reminder_core.settings import now
    stamp=now()
    with service.mutation,service.store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        window=service.window(identity,db)
        turn=db.execute('SELECT * FROM local_window_turns WHERE window_id=? '+('AND id=? ' if turn_id else '')+'ORDER BY rowid DESC LIMIT 1',
                        (identity,turn_id) if turn_id else (identity,)).fetchone()
        if not turn or turn['status']!='completed' or not turn['final_text'].strip():
            raise ValueError('目前没有可以推送的已完成结果')
        if automatic:
            if turn['auto_decided']:return {'status':'already_processed'}
            db.execute('UPDATE local_window_turns SET auto_decided=1 WHERE id=?',(turn['id'],))
            if window['push_mode']!='auto':return {'status':'off'}
        key='local-window:'+identity+':'+turn['id']
        url='http://127.0.0.1:8765/?view=local-windows&window='+identity
        metadata={'agent_id':window.get('agent_id','daxiaojie'),'source':'local-window','window_id':identity,'turn_id':turn['id'],
                  'card_type':'local_window','urgent':urgent,'url':url,'isolated':True}
        intent=MessageIntent(key=key,kind='direct',title=('哈基米' if window.get('agent_id')=='hakimi' else '本地窗口')+' · '+window['title'],text=summary(turn['final_text']) or '本轮已完成，请打开窗口查看结果。',
                             channels=('web','feishu'),source='local-window',url=url,priority=0 if urgent else 10,metadata=metadata)
        message_id=SqliteMessages.publish_in(db,intent,stamp)
        db.execute('INSERT OR IGNORE INTO local_window_pushes VALUES(?,?,?,?)',(identity,turn['id'],message_id,stamp))
        delivery=db.execute("SELECT status FROM message_deliveries WHERE message_id=? AND channel='feishu'",(message_id,)).fetchone()
        if urgent and delivery['status'] in ('pending','quiet','retry'):
            db.execute('INSERT INTO message_metadata(message_id,payload) VALUES(?,?) ON CONFLICT(message_id) DO UPDATE SET payload=excluded.payload',
                       (message_id,json.dumps(metadata,ensure_ascii=False)))
            db.execute('UPDATE message_intents SET priority=0 WHERE id=?',(message_id,))
            db.execute("UPDATE message_deliveries SET status='pending',available_at=?,updated_at=? WHERE message_id=? AND channel='feishu'",(stamp,stamp,message_id))
        service._event(db,identity,turn['id'],'push',{'message_id':message_id})
    return {'message_id':message_id,'status':delivery['status']}


def send(ctx,args):
    service=getattr(ctx,'service',None)
    if service is None or not hasattr(service,'queue_push'):raise ValueError('请从本地窗口内使用推送')
    return service.queue_push(args['window_id'],args.get('turn_id'),args.get('urgent',False))
