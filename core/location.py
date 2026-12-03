"""Latest browser-shared phone and computer fixes, stored separately."""
import datetime as dt
import json
import math
import re
import sqlite3
TZ = dt.timezone(dt.timedelta(hours=8))


def parse_time(value):
    value = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
    if value.tzinfo is None:
        raise ValueError('定位时间必须带时区')
    return value.astimezone(TZ)

MAX_AGE = dt.timedelta(hours=6)
MAX_ACCURACY = 1000
SCHEMA = '''CREATE TABLE IF NOT EXISTS user_location (
    id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL DEFAULT 0,
    device_id TEXT NOT NULL DEFAULT '', fix TEXT NOT NULL DEFAULT '{}');'''
COMPUTER_SCHEMA = SCHEMA.replace('user_location', 'computer_location')
TABLES = {'phone': 'user_location', 'computer': 'computer_location'}


def update_link(base, kind='phone'):
    """An owner-authenticated refresh page; no coordinates or login secrets in URLs."""
    from pathlib import Path
    if kind not in TABLES:
        raise ValueError('定位设备类型无效')
    origin = 'http://127.0.0.1:8765'
    try:
        hosts = json.loads((Path(base) / 'public-access' / 'config.json').read_text(encoding='utf-8-sig')).get('hosts', [])
        if hosts and isinstance(hosts[0], str) and re.fullmatch(r'[a-z0-9.-]+', hosts[0]):
            origin = 'https://' + hosts[0]
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    path = '/location-update?device=' + kind
    label = '更新%s位置' % ('手机' if kind == 'phone' else '电脑')
    return {'url': origin + path, 'path': path, 'markdown': '[%s](%s)' % (label, origin + path),
            'instruction': '请用%s打开此链接，页面会尝试定位并保存；若未登录或未授权，请按页面提示操作。更新后返回原聊天继续查询。' % ('手机' if kind == 'phone' else '电脑浏览器')}


def describe(row, stamp=None, kind='phone'):
    stamp = stamp or dt.datetime.now(TZ)
    result = {'enabled': bool(row and row['enabled']), 'device_id': row['device_id'] if row else '',
              'fix': json.loads(row['fix']) if row else {}, 'usable': False,
              'max_age_hours': 6, 'max_accuracy_m': MAX_ACCURACY, 'device_kind': kind}
    if not result['enabled']:
        result['reason'] = '尚未启用手机位置同步，请用手机打开工作台并允许定位。'
    elif not result['fix']:
        result['reason'] = '等待手机首次定位，暂不查询附近优惠。'
    else:
        age = stamp - parse_time(result['fix']['observed_at'])
        result['usable'] = dt.timedelta(minutes=-2) <= age <= MAX_AGE
        result['reason'] = '' if result['usable'] else '手机位置已超过 6 小时，请用手机打开工作台刷新定位。'
    if kind == 'computer':
        result['reason'] = result['reason'].replace('手机', '电脑浏览器')
    return result


def device_id(value):
    if not isinstance(value, str) or not re.fullmatch(r'[a-f0-9]{32}', value):
        raise ValueError('设备标识无效，请刷新页面')
    return value


class LocationRepository:
    def __init__(self, store, clock=None, kind='phone'):
        if kind not in TABLES:
            raise ValueError('定位设备类型无效')
        self.kind, self.table = kind, TABLES[kind]
        self.store = store
        self.clock = clock or (lambda: dt.datetime.now(TZ))

    def status(self):
        with self.store.connect() as db:
            return describe(db.execute(f'SELECT * FROM {self.table} WHERE id=1').fetchone(), self.clock(), self.kind)

    def enable(self, identity):
        identity = device_id(identity)
        with self.store.connect() as db:
            # Changing the source device must not carry the old device's fix forward.
            db.execute(f"INSERT INTO {self.table}(id,enabled,device_id,fix) VALUES(1,1,?,'{{}}') "
                       "ON CONFLICT(id) DO UPDATE SET enabled=1,device_id=excluded.device_id,"
                       "fix=CASE WHEN device_id=excluded.device_id THEN fix ELSE '{}' END", (identity,))
        return self.status()

    def disable(self):
        with self.store.connect() as db:
            db.execute(f"UPDATE {self.table} SET enabled=0,fix='{{}}' WHERE id=1")
        return self.status()

    def report(self, body):
        allowed = {'device_id', 'latitude', 'longitude', 'accuracy_m', 'observed_at', 'coordinate_system', 'source'}
        if set(body) != allowed or body['coordinate_system'] != 'GCJ-02' or body['source'] != 'amap-' + self.kind:
            raise ValueError('定位格式无效，需要高德坐标')
        identity = device_id(body['device_id'])
        for key, low, high in [('latitude', -90, 90), ('longitude', -180, 180), ('accuracy_m', 0, MAX_ACCURACY)]:
            value = body[key]
            if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
                raise ValueError('定位精度不足或坐标无效，请检查设备精确定位')
        if body['accuracy_m'] <= 0:
            raise ValueError('定位结果没有有效精度，不能用于附近门店查询')
        if not isinstance(body['observed_at'], str):
            raise ValueError('定位时间格式无效')
        observed = parse_time(body['observed_at'])
        age = self.clock() - observed
        if not dt.timedelta(minutes=-2) <= age <= dt.timedelta(minutes=10):
            raise ValueError('定位结果过期，请重新获取')
        fix = {k: body[k] for k in allowed - {'device_id'}}
        fix['observed_at'] = observed.isoformat(timespec='seconds')
        fix['received_at'] = self.clock().isoformat(timespec='seconds')
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute(f'SELECT * FROM {self.table} WHERE id=1').fetchone()
            if not row or not row['enabled'] or row['device_id'] != identity:
                raise ValueError('这台设备尚未启用同步，或已换用另一台设备')
            previous = json.loads(row['fix'])
            if previous and parse_time(previous['observed_at']) > observed:
                raise ValueError('已保留更新的位置，忽略延迟上报')
            db.execute(f'UPDATE {self.table} SET fix=? WHERE id=1', (json.dumps(fix),))
        return self.status()


def read_location(path, stamp=None, kind='phone'):
    """Read-only lookup for the WSL Claude MCP; never constructs a Windows service."""
    if kind not in TABLES:
        raise ValueError('定位设备类型无效')
    try:
        with sqlite3.connect('file:' + str(path) + '?mode=ro', uri=True) as db:
            db.row_factory = sqlite3.Row
            return describe(db.execute(f'SELECT * FROM {TABLES[kind]} WHERE id=1').fetchone(), stamp, kind)
    except sqlite3.Error:
        return describe(None, stamp, kind)


def preferred_location(path, stamp=None):
    """First usable shared fix: phone, then computer; None when neither is usable.

    The caller must still ask the user when this returns None; never fall back to
    a guessed or default coordinate.
    """
    for kind in ('phone', 'computer'):
        status = read_location(path, stamp, kind)
        if status['usable']:
            status['kind'] = kind
            return status
    return None
