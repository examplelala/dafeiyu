"""Local-window HTTP routes; common owner auth/CSRF stays in serve.Handler."""
import json
import re
import time
import urllib.parse
from .agent_bridge import BridgeUnavailable
from .local_windows import WindowConflict

PREFIX='/api/local-windows'


def handle(handler,path,body=None):
    service=handler.server.local_windows()
    verb=handler.command
    suffix=path[len(PREFIX):].strip('/')
    parts=suffix.split('/') if suffix else []
    try:
        if verb=='GET' and not parts:
            return handler.reply(200,service.listing(urllib.parse.parse_qs(urllib.parse.urlsplit(handler.path).query).get("archived")==["1"]))
        if verb=='GET' and parts==['events']:
            service.require();return stream(handler,service)
        service.require()
        if verb=='POST' and not parts:
            return handler.reply(201,service.create(body.get('title',''),body.get('title_source')))
        if not parts:return handler.reply(405,{'error':'不支持此操作'})
        identity=parts[0]
        if verb=='GET' and len(parts)==1 or verb=='GET' and parts[1:]==['messages']:
            return handler.reply(200,service.snapshot(identity))
        if verb=='GET' and parts[1:]==['events']:
            service.window(identity);return stream(handler,service,identity)
        # /id/media/turn/source/index contains five segments.
        if verb=='GET' and len(parts)==5 and parts[1]=='media':
            raw,mime,name=service.media(identity,parts[2],parts[3],int(parts[4]))
            image=mime in ('image/png','image/jpeg','image/gif','image/webp')
            return handler.reply(200,raw,mime if image else 'application/octet-stream',headers={
                'Content-Disposition':('inline' if image else 'attachment')+"; filename*=UTF-8''"+urllib.parse.quote(name),'X-Content-Type-Options':'nosniff'})
        if verb=='POST' and parts[1:]==['send']:
            return handler.reply(202,service.send(identity,body.get('text',''),body.get('client_id'),body.get('images')))
        if verb=='PATCH' and len(parts)==1 or verb=='POST' and parts[1:]==['update']:
            return handler.reply(200,service.update(identity,body))
        if verb=='POST' and parts[1:]==['stop']:
            return handler.reply(202,service.stop(identity))
        if verb=='POST' and parts[1:]==['push']:
            from reminder_core import capabilities as caps
            context=caps.Context(service,None,service.store)
            result=caps.execute('window.push',dict(body,window_id=identity),context,confirm=True)
            return handler.reply(202,result)
        if verb=='POST' and len(parts)==4 and parts[1]=='permissions' and parts[3]=='resolve':
            return handler.reply(202,service.resolve(identity,parts[2],body.get('action'),body.get('answer')))
        if verb=='POST' and parts[1:]==['archive'] or verb=='DELETE' and len(parts)==1:
            return handler.reply(200,service.archive(identity,delete_remote=verb=='DELETE'))
        return handler.reply(404,{'error':'窗口接口不存在'})
    except WindowConflict as exc:return handler.reply(409,{'error':str(exc)})
    except BridgeUnavailable as exc:return handler.reply(503,{'error':str(exc)})
    except (ValueError,TypeError,KeyError):return handler.reply(400,{'error':'请求无效或窗口不存在'})


def stream(handler,service,identity=None):
    query=urllib.parse.parse_qs(urllib.parse.urlsplit(handler.path).query)
    try:after=int(handler.headers.get('Last-Event-ID') or query.get('after',['0'])[0])
    except ValueError:raise ValueError('事件游标无效') from None
    handler.send_response(200)
    for k,v in {'Content-Type':'text/event-stream; charset=utf-8','Cache-Control':'no-cache, no-transform','Connection':'keep-alive','X-Accel-Buffering':'no','X-Content-Type-Options':'nosniff'}.items():handler.send_header(k,v)
    handler.end_headers()
    handler.close_connection=True
    def send(event,data,seq=None):
        prefix=('id: '+str(seq)+'\n') if seq is not None else ''
        handler.wfile.write((prefix+'event: '+event+'\ndata: '+json.dumps(data,ensure_ascii=False)+'\n\n').encode());handler.wfile.flush()
    try:
        send('connection',{'connected':service.connected})
        last_ping=time.monotonic();connected=service.connected
        while not service.stopped.is_set():
            if not handler.authenticated():break
            with service.store.connect() as db:
                high=db.execute('SELECT COALESCE(MAX(seq),0) FROM local_window_events').fetchone()[0]
                if after>high:after=0;send('reset',{},0)
                rows=db.execute('SELECT seq,window_id FROM local_window_events WHERE seq>? '+('AND window_id=? ' if identity else '')+'ORDER BY seq LIMIT 200',
                                (after,identity) if identity else (after,)).fetchall()
            if rows:
                # Raw frames are durable server-side. Browsers receive bounded invalidations.
                for row in rows:send('changed',{'window_id':row['window_id']},row['seq']);after=row['seq']
            if service.connected!=connected:
                connected=service.connected;send('connection',{'connected':connected})
            if time.monotonic()-last_ping>8:
                handler.wfile.write(b': keepalive\n\n');handler.wfile.flush();last_ping=time.monotonic()
            service.stopped.wait(.4)
    except (BrokenPipeError,ConnectionResetError,TimeoutError,OSError):pass
