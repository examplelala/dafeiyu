"""Convert and name browser coordinates using Amap server-side Web APIs."""
import json
import math
import re
import urllib.parse
import urllib.request
from .chat_artifacts import config


def point(body):
    if not isinstance(body, dict) or set(body) != {'longitude', 'latitude'}:
        raise ValueError('坐标转换需要一组浏览器经纬度')
    for key, bound in [('longitude', 180), ('latitude', 90)]:
        value = body[key]
        if type(value) not in (int, float) or not math.isfinite(value) or not -bound <= value <= bound:
            raise ValueError('浏览器坐标无效')
    return body['longitude'], body['latitude']


def web_key(base):
    settings = config(base)
    parts = urllib.parse.urlsplit(settings.get('mcp_url', ''))
    key = settings.get('web_key') or (urllib.parse.parse_qs(parts.query).get('key', [''])[0]
                                     if parts.hostname == 'mcp.amap.com' else '')
    if not key:
        raise ValueError('尚未配置高德 Web 服务坐标转换凭据')
    return key


def convert(base, body, opener=None):
    longitude, latitude = point(body)
    key = web_key(base)
    url = 'https://restapi.amap.com/v3/assistant/coordinate/convert?' + urllib.parse.urlencode({
        'key': key, 'locations': f'{longitude:.6f},{latitude:.6f}', 'coordsys': 'gps', 'output': 'JSON'})
    opener = opener or urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url, timeout=12) as response:
            data = json.loads(response.read(64 * 1024).decode('utf-8'))
    except Exception as exc:
        raise ValueError('浏览器已取得位置，高德坐标转换暂时不可用（%s）' % type(exc).__name__) from None
    if not isinstance(data, dict) or data.get('status') != '1':
        code = data.get('infocode', '') if isinstance(data, dict) else ''
        code = code if isinstance(code, str) and re.fullmatch(r'\d{5}', code) else '未知错误'
        raise ValueError('浏览器已取得位置，高德坐标转换失败（%s）' % code)
    try:
        raw = data['locations']
        if not isinstance(raw, str):
            raise ValueError()
        lng, lat = raw.split(',')
        result = {'longitude': float(lng), 'latitude': float(lat)}
        point(result)
    except (ValueError, TypeError, KeyError):
        raise ValueError('高德未返回有效的转换坐标，请稍后重试') from None
    return result | {'coordinate_system': 'GCJ-02'}


def place(base, body, opener=None):
    """Name a GCJ-02 point. Lookup only; never replaces or persists a device fix."""
    longitude, latitude = point(body)
    url = 'https://restapi.amap.com/v3/geocode/regeo?' + urllib.parse.urlencode({
        'key': web_key(base), 'location': f'{longitude:.6f},{latitude:.6f}',
        'extensions': 'base', 'output': 'JSON'})
    opener = opener or urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url, timeout=8) as response:
            data = json.loads(response.read(128 * 1024).decode('utf-8'))
    except Exception:
        raise ValueError('地名暂时无法查询，可在地图中查看位置') from None
    geo = data.get('regeocode') if isinstance(data, dict) and data.get('status') == '1' else None
    if not isinstance(geo, dict):
        raise ValueError('地名暂时无法查询，可在地图中查看位置')
    address = geo.get('formatted_address')
    if not isinstance(address, str) or not address.strip():
        component = geo.get('addressComponent')
        component = component if isinstance(component, dict) else {}
        parts = []
        for key in ('province', 'city', 'district', 'township'):
            value = component.get(key)
            if isinstance(value, str) and value.strip() and value not in parts:
                parts.append(value.strip())
        address = ''.join(parts)
    if not address.strip():
        raise ValueError('地名暂时无法查询，可在地图中查看位置')
    return {'label': address.strip()[:240], 'source': 'amap-regeocode'}
