"""Owner-side cc-connect Bridge transport. Browser clients never see its token."""
from __future__ import annotations
import asyncio
import concurrent.futures
import json
import logging
import threading
import urllib.parse
import urllib.request

LOG = logging.getLogger(__name__)


class BridgeUnavailable(RuntimeError):
    pass


class AgentBridge:
    CAPABILITIES = ['text', 'image', 'file', 'card', 'buttons', 'typing',
                    'preview', 'update_message', 'delete_message', 'turn_lifecycle']

    def __init__(self, config, receive, connection_changed=None):
        self.config = dict(config)
        parsed = urllib.parse.urlsplit(config['url'])
        if parsed.scheme != 'http' or parsed.hostname not in ('127.0.0.1', 'localhost', '::1') or parsed.username or parsed.password:
            raise ValueError('Bridge 必须使用本机回环地址')
        self.base = config['url'].rstrip('/')
        self.project = config['project']
        self.receive = receive
        self.connection_changed = connection_changed or (lambda connected: None)
        self.connected = False
        self.stopped = threading.Event()
        self.loop = self.ws = self.thread = None

    def start(self):
        if self.thread is None:
            self.thread = threading.Thread(target=lambda: asyncio.run(self._run()), daemon=True, name='local-window-bridge')
            self.thread.start()
        return self

    def rest(self, method, path='/bridge/sessions', *, query=None, body=None):
        query = dict(query or {})
        query.setdefault('project', self.project)
        if body is not None:
            body = dict(body)
            body['project'] = query['project']
        request = urllib.request.Request(self.base + path + '?' + urllib.parse.urlencode(query),
            data=None if body is None else json.dumps(body).encode(), method=method,
            headers={'Authorization': 'Bearer ' + self.config['token'], 'Content-Type': 'application/json'})
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=12) as response:
                value = json.load(response)
            if not value.get('ok'):
                raise BridgeUnavailable('Bridge 未确认操作结果，请刷新后核对')
            return value['data']
        except (OSError, ValueError) as exc:
            raise BridgeUnavailable('Bridge 请求未确认，请检查连接后核对；未自动重复操作') from None

    def send(self, payload):
        if not self.connected or self.loop is None or self.ws is None:
            raise BridgeUnavailable('Bridge 未连接，内容已保留，请连接恢复后发送')
        data = dict(payload)
        data.setdefault('project', self.project)
        try:
            future = asyncio.run_coroutine_threadsafe(self.ws.send(json.dumps(data, ensure_ascii=False)), self.loop)
            future.result(timeout=8)
        except Exception:
            raise BridgeUnavailable('消息发送结果待核对，请勿重复发送') from None

    async def _heartbeat(self, ws):
        while True:
            await asyncio.sleep(20)
            await ws.send(json.dumps({'type': 'ping'}))

    async def _run(self):
        self.loop = asyncio.get_running_loop()
        delay = 1
        try:
            import websockets
        except ImportError:
            LOG.error('Local windows require websockets; see requirements-local-windows.txt')
            self.connection_changed(False)
            return
        uri = self.base.replace('http:', 'ws:', 1) + '/bridge/ws?' + urllib.parse.urlencode({'token': self.config['token']})
        while not self.stopped.is_set():
            try:
                async with websockets.connect(uri, ping_interval=20, max_size=16*1024*1024, open_timeout=10, close_timeout=2) as ws:
                    self.ws = ws
                    await ws.send(json.dumps({'type': 'register', 'platform': 'web', 'capabilities': self.CAPABILITIES,
                        'metadata': {'adapter': 'dafeiyu-workbench', 'progress_style': 'card',
                                     'supports_progress_card_payload': True}}))
                    ack = json.loads(await asyncio.wait_for(ws.recv(), 10))
                    if ack.get('type') != 'register_ack' or not ack.get('ok'):
                        raise BridgeUnavailable('Bridge 注册失败')
                    self.connected = True
                    delay = 1
                    self.connection_changed(True)
                    heartbeat = asyncio.create_task(self._heartbeat(ws))
                    try:
                        async for raw in ws:
                            frame = json.loads(raw)
                            if frame.get('type') == 'preview_start':
                                await ws.send(json.dumps({'type': 'preview_ack', 'ref_id': frame['ref_id'],
                                    'preview_handle': frame['reply_ctx']}))
                            # Do not perform transport writes from this reader's own event loop.
                            try:
                                await asyncio.to_thread(self.receive, frame)
                            except Exception:
                                LOG.exception('A local-window event could not be persisted')
                                raise
                    finally:
                        heartbeat.cancel()
                        await asyncio.gather(heartbeat, return_exceptions=True)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                # URLs and underlying exception text can contain the bridge credential.
                LOG.warning('Bridge disconnected (%s)', type(exc).__name__)
            finally:
                self.connected = False
                self.ws = None
                self.connection_changed(False)
            for _ in range(delay*5):
                if self.stopped.is_set(): break
                await asyncio.sleep(.2)
            delay = min(delay*2, 15)

    def close(self):
        self.stopped.set()
        if self.loop and self.ws:
            try: asyncio.run_coroutine_threadsafe(self.ws.close(), self.loop).result(3)
            except Exception: pass
        if self.thread: self.thread.join(4)
