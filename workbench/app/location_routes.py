"""Authenticated location settings and a separate Amap SDK document."""
import json
import urllib.parse
from core.location import LocationRepository
from .chat_artifacts import config


def snapshot(store):
    return LocationRepository(store).status() | {
        'computer': LocationRepository(store, kind='computer').status()}

PROVIDER_CSP = (
    "default-src 'none'; script-src 'self' 'unsafe-eval' https://webapi.amap.com https://*.amap.com; "
    "connect-src 'self' https://*.amap.com https://*.autonavi.com https://*.amap.cn; "
    "style-src 'self' 'unsafe-inline'; img-src data: https://*.amap.com https://*.autonavi.com; "
    "worker-src blob:; frame-src https://*.amap.com https://*.autonavi.com; "
    "frame-ancestors 'self'; base-uri 'none'; form-action 'none'")


def get(handler, path):
    if path == '/api/location':
        return handler.reply(200, snapshot(handler.server.store))
    if path == '/location-update':
        from pathlib import Path
        from .assets import version_links
        device = urllib.parse.parse_qs(urllib.parse.urlsplit(handler.path).query).get('device', ['auto'])[0]
        if device not in ('phone', 'computer', 'auto'):
            raise ValueError('定位设备类型无效')
        static = Path(__file__).resolve().parents[1] / 'static'
        body = version_links((static / 'location-update.html').read_text(encoding='utf-8'), static)
        return handler.reply(200, body.replace('{{TOKEN}}', handler.server.token).encode(), 'text/html; charset=utf-8')
    if path == '/location-provider':
        settings = config(handler.server.store.path.parent)
        data = json.dumps({'key': settings.get('js_key', ''), 'jsCode': settings.get('js_code', '')}).replace('<', '\\u003c')
        html = ('<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>设备定位</title>'
                '<script type="application/json" id="location-config">' + data + '</script>'
                '<script src="/location-provider.js" defer></script></html>')
        return handler.reply(200, html.encode(), 'text/html; charset=utf-8',
                             headers={'Content-Security-Policy': PROVIDER_CSP, 'Referrer-Policy': 'strict-origin-when-cross-origin'})
    raise ValueError('定位接口不存在')


def post(handler, path, body):
    if path == '/api/location/place':
        from .location_conversion import place
        return handler.reply(200, place(handler.server.store.path.parent, body))
    if path == '/api/location/convert':
        from .location_conversion import convert
        return handler.reply(200, convert(handler.server.store.path.parent, body))
    kind = body.get('device_kind', 'phone')
    if path == '/api/location/report':
        kind = 'computer' if body.get('source') == 'amap-computer' else 'phone'
    locations = LocationRepository(handler.server.store, kind=kind)
    if path == '/api/location/enable' and set(body) in ({'device_id'}, {'device_id', 'device_kind'}):
        locations.enable(body['device_id'])
        return handler.reply(200, snapshot(handler.server.store))
    if path == '/api/location/disable' and set(body) <= {'device_kind'}:
        locations.disable()
        return handler.reply(200, snapshot(handler.server.store))
    if path == '/api/location/report':
        locations.report(body)
        return handler.reply(200, snapshot(handler.server.store))
    raise ValueError('定位请求格式无效')
