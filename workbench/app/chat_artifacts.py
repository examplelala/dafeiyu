"""Durable, owner-only HTML exhibits, shared by CLI skills and chat tools."""
from __future__ import annotations

import html
import json
import os
from pathlib import Path
import re
import tempfile
import uuid

from .map_schema import coordinate, reference_point, text, timestamp, validate_map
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


def complete_travel_endpoints(data):
    """Use an explicit origin, or a validated reference, only when unambiguous."""
    points, routes = data.get('points'), data.get('routes')
    if (data.get('intent') != 'travel' or not isinstance(points, list) or not isinstance(routes, list)
            or not all(isinstance(point, dict) for point in points)
            or not all(isinstance(route, dict) for route in routes)):
        return data
    missing = [route for route in routes if not route.get('origin_id')]
    if not missing:
        return data
    points = [dict(point, id=point.get('id') or 'point-%d' % (i+1)) for i, point in enumerate(points)]
    routes = [dict(route) for route in routes]
    origins = [point for point in points if point.get('role') in ('origin', '起点', 'start')]
    if len(origins) > 1:
        raise ValueError('多个起点的出行图必须明确提供 origin_id，不能猜测路线起点')
    reference = data.get('reference')
    origin = origins[0] if len(origins) == 1 else None
    if not origins and reference:
        for point in points:
            if (point.get('role') not in ('destination', '终点', 'end')
                    and (point.get('role') in ('center', '中心', '中心点') or point.get('name') == reference['name'])
                    and coordinate(point.get('location')) == reference['location']):
                origin = point
                break
        if origin is None:
            identifiers = {point['id'] for point in points}
            identifier = 'reference-origin'
            while identifier in identifiers:
                identifier += '-1'
            origin = {'id': identifier, 'name': reference['name'], 'location': reference['location'],
                      'details': [{'label': '定位时间', 'value': reference['observed_at']}] if reference.get('observed_at') else []}
            if reference.get('accuracy_m'):
                origin['details'].append({'label': '定位精度', 'value': '约 %g 米' % reference['accuracy_m']})
            points.append(origin)
        origin['role'] = 'origin'
    if origin is None:
        return data
    for route in routes:
        if route.get('origin_id'):
            continue
        route['origin_id'] = origin['id']
        if not route.get('destination_id'):
            others = [point for point in points if point['id'] != origin['id']]
            destinations = [point for point in others if point.get('role') in ('destination', '终点', 'end')]
            candidates = destinations if len(destinations) == 1 else others
            if len(candidates) != 1:
                raise ValueError('多个目的地的出行图必须明确提供 destination_id，不能猜测路线终点')
            route['destination_id'] = candidates[0]['id']
    return dict(data, points=points, routes=routes)


def prepare_map(data, base):
    """Resolve an opted-in device reference once; historic reads stay snapshots."""
    if not isinstance(data, dict):
        raise ValueError('地图数据必须为对象')
    data = dict(data)
    data.setdefault('intent', 'position')
    device = data.pop('user_location', None)
    if device is not None:
        if device not in ('phone', 'computer'):
            raise ValueError('user_location 必须为 phone 或 computer')
        if data.get('reference') is not None:
            raise ValueError('用户位置与指定参照点只能选择一种')
        from core.location import read_location, preferred_location
        path = Path(base) / 'reminder.sqlite3'
        if device == 'computer':
            # An explicit computer reference is authoritative; do not switch devices.
            raw = read_location(path, kind='computer')
            reason = raw['reason']
            status = dict(raw, kind='computer') if raw['usable'] else None
        else:
            # Phone is preferred; fall back to computer when the phone fix is unusable.
            status = preferred_location(path)
            reason = '手机和电脑位置都不可用或已过期。'
        if status is not None:
            actual = status['kind']
            fix = status['fix']
            data['reference'] = {'name': '我的位置（%s最近定位）' % ('手机' if actual == 'phone' else '电脑'),
                'kind': 'user', 'location': [fix['longitude'], fix['latitude']],
                'observed_at': fix['observed_at'], 'accuracy_m': fix['accuracy_m']}
            data['location_device'] = actual
        else:
            data['location_note'] = '暂时无法取得有效定位：' + reason + '请更新定位或指定参照点。'
            data['location_device'] = device
    reference = data.get('reference')
    if isinstance(reference, dict) and reference.get('kind') == 'user':
        from core.location import MAX_AGE, MAX_ACCURACY, parse_time
        import datetime as dt
        try:
            age = dt.datetime.now(dt.timezone.utc) - parse_time(reference['observed_at'])
            accuracy = reference['accuracy_m']
            usable = (dt.timedelta(minutes=-2) <= age <= MAX_AGE
                      and not isinstance(accuracy, bool) and isinstance(accuracy, (int, float))
                      and 0 < accuracy <= MAX_ACCURACY)
        except (KeyError, ValueError, TypeError):
            usable = False
        if not usable:
            data.pop('reference')
            data['location_note'] = '暂时无法取得有效定位：定位时间或精度不满足要求，请刷新设备定位。'
            data['location_device'] = data.get('location_device') or device or 'phone'
    if (device is not None or isinstance(reference, dict) and reference.get('kind') == 'user') and 'reference' not in data:
        points = data.get('points', [])
        if isinstance(points, list):
            data['points'] = [{k: v for k, v in point.items() if k not in (
                'distance', 'distance_m', 'distance_kind', 'travel_time')} if isinstance(point, dict) else point for point in points]
    if data.get('reference') is not None:
        data['reference'] = reference_point(data['reference'])
    normalized = validate_map(complete_travel_endpoints(data))
    for route in normalized['routes']:
        if route['mode'] != 'straight' and route['geometry_status'] == 'unavailable' and '未取得路线轨迹' not in route['note']:
            route['note'] = (route['note'] + '\n' if route['note'] else '') + '未取得路线轨迹，地图仅显示已确认地点和出行信息。'
    return normalized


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
            item['map'] = prepare_map(payload.get('map'), self.base)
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
        receipt = {key: item[key] for key in ('id', 'kind', 'title', 'summary', 'created_at')} | {
            'url': (origin or 'http://127.0.0.1:8765') + link,
            'path': link,
            'markdown': '[%s](%s)' % (item['title'].replace('[', '').replace(']', ''),
                                     (origin or 'http://127.0.0.1:8765') + link)}
        if item['kind'] == 'map' and item['map'].get('location_note') and item['map'].get('location_device'):
            from core.location import update_link
            receipt['location_update'] = update_link(self.base, item['map']['location_device'])
            receipt['markdown'] += '\n\n' + receipt['location_update']['markdown']
        return receipt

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
        if data['map']['location_note'] and data['map'].get('location_device'):
            from core.location import update_link
            data['locationUpdate'] = update_link(self.base, data['map']['location_device'])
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
