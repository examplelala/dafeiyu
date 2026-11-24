"""Durable, owner-only HTML exhibits, shared by CLI skills and chat tools."""
from __future__ import annotations

import html
import json
import os
from pathlib import Path
import re
import tempfile
import uuid

from .map_schema import coordinate, text, timestamp, validate_map
from .visual_schema import validate_chart, validate_diagram

BASE = Path(__file__).resolve().parents[1]
IDENTIFIER = re.compile(r'[a-f0-9]{32}')
MAX_BYTES = 2 * 1024 * 1024
# No same-origin permission: even a custom script cannot read the workbench's
# cookies, DOM, CSRF token or authenticated APIs. Enforced on direct visits too.
CONTENT_CSP = (
    "sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox; "
    "default-src 'none'; script-src 'unsafe-inline' 'unsafe-eval' https://webapi.amap.com https://*.amap.com; "
    "style-src 'unsafe-inline'; img-src data: blob: https://*.amap.com https://*.autonavi.com https://*.amap.cn; "
    "connect-src https://*.amap.com https://*.autonavi.com https://*.amap.cn; "
    "worker-src blob:; child-src blob:; frame-ancestors 'self'; base-uri 'none'; form-action 'none'"
)
VISUAL_CSP = (
    "sandbox allow-scripts allow-downloads; default-src 'none'; "
    "script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; "
    "connect-src 'none'; font-src 'none'; frame-ancestors 'self'; base-uri 'none'; form-action 'none'"
)


def visual_document(kind, item=None):
    """Trusted self-contained runtime; model input travels only as inert JSON."""
    if kind not in ('diagram', 'chart'):
        raise ValueError('未知绘图类型')
    static = BASE / 'static'
    vendor = 'mermaid-12.3.0.min.js' if kind == 'diagram' else 'echarts-6.1.0.min.js'
    data = None if item is None else {'kind': kind, 'raw': item[kind], 'title': item['title']}
    encoded = json.dumps(data, ensure_ascii=False, allow_nan=False).replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026')
    scripts = [(static / name).read_text(encoding='utf-8') for name in (
        'vendor/' + vendor, 'fish-markdown.js', 'chat-visuals.js')]
    if any('</script' in script.lower() for script in scripts):
        raise ValueError('绘图库包含不支持的内联脚本结束标记')
    init = '''
const initial=JSON.parse(document.getElementById('visual-data').textContent);
let mounted=false;
function mount(data){
 if(mounted||!data||data.kind!==KIND)return;
 mounted=true;document.body.append(ChatVisuals.create(data.kind,data.raw,{title:data.title,expanded:true}));
 const height=()=>parent.postMessage({type:'dafeiyu-visual-height',height:Math.ceil(document.body.getBoundingClientRect().height)+16},'*');
 new ResizeObserver(height).observe(document.body);height();
}
if(initial)mount(initial);
else addEventListener('message',event=>{if(event.source===parent&&event.data?.type==='dafeiyu-visual-data')mount(event.data);});
'''.replace('KIND', json.dumps(kind))
    return ('<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>图示与图表 · 大肥鱼</title><style>' + (static / 'chat-visuals.css').read_text(encoding='utf-8') +
            '</style><body class="visual-document"><script id="visual-data" type="application/json">' + encoded +
            '</script>' + ''.join('<script>' + s + '</script>' for s in scripts) + '<script>' + init + '</script></body></html>')


def config(base=BASE):
    path = Path(base) / 'map-config.json'
    data = json.loads(path.read_text(encoding='utf-8-sig')) if path.is_file() else {}
    return {**data, **{key: os.environ[name] for key, name in (
        ('mcp_url', 'DAFEIYU_AMAP_MCP_URL'), ('js_key', 'DAFEIYU_AMAP_JS_KEY'),
        ('js_code', 'DAFEIYU_AMAP_JS_CODE')) if os.environ.get(name)}}



class ArtifactStore:
    def __init__(self, base=BASE):
        self.base = Path(base)
        self.root = self.base / 'chat-artifacts'

    def create(self, payload):
        if not isinstance(payload, dict) or payload.get('kind') not in ('map', 'html', 'diagram', 'chart'):
            raise ValueError('展示类型必须为 map、html、diagram 或 chart')
        item = {'version': 1, 'id': uuid.uuid4().hex, 'kind': payload['kind'],
                'title': text(payload.get('title', '交互展示'), 120),
                'summary': text(payload.get('summary', ''), 800), 'created_at': timestamp()}
        if item['kind'] == 'map':
            item['map'] = validate_map(payload.get('map'))
        elif item['kind'] in ('diagram', 'chart'):
            kind = item['kind']
            item[kind] = validate_diagram(payload.get(kind)) if kind == 'diagram' else validate_chart(payload.get(kind))
            item['renderer_version'] = 'mermaid-12.3.0' if kind == 'diagram' else 'echarts-6.1.0'
        else:
            item['html'] = text(payload.get('html'), MAX_BYTES)
            if not item['html'].strip():
                raise ValueError('HTML 内容不能为空')
        encoded = json.dumps(item, ensure_ascii=False, allow_nan=False).encode()
        if len(encoded) > MAX_BYTES:
            raise ValueError('展示内容不能超过 2 MB')
        self.root.mkdir(parents=True, exist_ok=True)
        # Atomic publication: readers never see a half-written exhibit.
        with tempfile.NamedTemporaryFile(dir=self.root, suffix='.tmp', delete=False) as file:
            temporary = Path(file.name)
            file.write(encoded)
        try:
            os.replace(temporary, self.root / (item['id'] + '.json'))
        finally:
            temporary.unlink(missing_ok=True)
        return self.receipt(item)

    def read(self, identifier):
        if not isinstance(identifier, str) or not IDENTIFIER.fullmatch(identifier):
            return None
        path = self.root / (identifier + '.json')
        if not path.is_file() or path.is_symlink() or path.stat().st_size > MAX_BYTES:
            return None
        return json.loads(path.read_text(encoding='utf-8'))

    def receipt(self, item):
        identifier = item['id']
        link = '/artifacts/' + identifier
        origin = ''
        public_config = self.base / 'public-access' / 'config.json'
        if public_config.is_file():
            hosts = json.loads(public_config.read_text(encoding='utf-8-sig')).get('hosts', [])
            if hosts and re.fullmatch(r'[a-z0-9.-]+', hosts[0]):
                origin = 'https://' + hosts[0]
        return {key: item[key] for key in ('id', 'kind', 'title', 'summary', 'created_at')} | {
            'url': (origin or 'http://127.0.0.1:8765') + link,
            'path': link,
            'markdown': '[%s](%s)' % (item['title'].replace('[', '').replace(']', ''),
                                     (origin or 'http://127.0.0.1:8765') + link)}

    def content(self, item):
        if item['kind'] in ('diagram', 'chart'):
            kind = item['kind']
            value = validate_diagram(item[kind]) if kind == 'diagram' else validate_chart(item[kind])
            return visual_document(kind, dict(item, **{kind: value}))
        if item['kind'] == 'html':
            return item['html']
        settings = config(self.base)
        # Credentials are read at display time, never saved with the map data.
        data = {key: item[key] for key in ('title', 'summary', 'map')}
        data['map'] = validate_map(item['map'])
        data['key'] = settings.get('js_key', '')
        data['jsCode'] = settings.get('js_code', '')
        serialized = json.dumps(data, ensure_ascii=False).replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026')
        static = BASE / 'static'
        return (static / 'map-artifact.html').read_text(encoding='utf-8').replace(
            '{{STYLE}}', (static / 'map-artifact.css').read_text(encoding='utf-8')).replace(
            '{{SCRIPT}}', (static / 'map-artifact.js').read_text(encoding='utf-8')).replace('{{DATA}}', serialized)


def standalone(item):
    """A normal owner-authenticated wrapper; only its child is sandboxed."""
    title = html.escape(item['title'])
    return ('<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>' + title + ' · 大肥鱼</title><link rel="stylesheet" href="/chat-artifacts.css">'
            '<body class="artifact-standalone"><main><header><a href="/?view=fish">大肥鱼 / 交互展示</a>'
            '<h1>' + title + '</h1></header><iframe title="' + title + '" '
            'sandbox="allow-scripts allow-popups allow-popups-to-escape-sandbox' + (' allow-downloads' if item['kind'] in ('diagram', 'chart') else '') + '" '
            'referrerpolicy="no-referrer" src="/artifacts/' + item['id'] + '/content"></iframe></main></body></html>')
