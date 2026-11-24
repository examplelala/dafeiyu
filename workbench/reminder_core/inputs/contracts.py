"""Source definitions, validation and attributed input records."""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import re

from ..settings import now, parse_time
from chat_history.parsers import clean


class InputError(ValueError):
    def __init__(self, message, code='INVALID_SOURCE', status=400):
        super().__init__(message)
        self.code, self.status = code, status


def field(key, label, kind='text', required=False, default='', **options):
    return dict(key=key, label=label, type=kind, required=required, default=default, **options)


CONNECTORS = {
    'local.files': dict(category='local', label='文件或文件夹', parsers=['auto', 'codex', 'claude', 'fish', 'text', 'json', 'jsonl', 'csv', 'memory'], connection=None,
        fields=[], binding_fields=[field('path', '文件或文件夹的绝对路径', required=True)], modes=['current', 'window']),
    'mail.imap': dict(category='external', label='邮箱', parsers=['mail'], connection='imap',
        fields=[field('mailbox', '邮件文件夹', default='INBOX', required=True)], modes=['window']),
    'feishu.sheets': dict(category='external', label='飞书电子表格', parsers=['table'], connection='feishu',
        fields=[field('spreadsheet_token', '电子表格 Token', required=True), field('sheet_id', '工作表 ID', required=True),
                field('key_columns', '业务键列（逗号分隔，可选）')], modes=['current']),
    'feishu.bitable': dict(category='external', label='飞书多维表格', parsers=['table'], connection='feishu',
        fields=[field('app_token', '多维表格 App Token', required=True), field('table_id', '数据表 ID', required=True), field('view_id', '视图 ID（可选）')], modes=['current']),
    'feishu.document': dict(category='external', label='飞书文档', parsers=['text'], connection='feishu',
        fields=[field('document_id', '文档 ID', required=True)], modes=['current']),
    'feishu.tasks': dict(category='external', label='飞书任务', parsers=['table'], connection='feishu', fields=[], modes=['current']),
    'feishu.calendar': dict(category='external', label='飞书日历', parsers=['table'], connection='feishu',
        fields=[field('calendar_id', '日历 ID', required=True), field('horizon_hours', '未来小时数', 'number', default=72)], modes=['current']),
    'web.page': dict(category='external', label='公开网页', parsers=['text'], connection=None,
        fields=[field('url', '公开网页链接', required=True)], modes=['current']),
    'web.search': dict(category='external', label='网页搜索', parsers=['search'], connection='search',
        fields=[field('query', '搜索目标', required=True), field('site', '限定网站（可选）'), field('count', '最多结果数', 'number', default=5)], modes=['current']),
    'dafeiyu.records': dict(category='internal', label='大肥鱼内部记录', parsers=['internal'], connection=None,
        fields=[field('collection', '记录类型', 'select', True, 'items', choices=['items', 'reminders', 'progress', 'conversations', 'executions', 'memory'])], modes=['current', 'window']),
}
PARSER_NAMES = {'auto': '自动识别', 'codex': 'Codex 聊天', 'claude': 'Claude Code 聊天', 'fish': '小鱼原生聊天',
                'text': '文本 / Markdown', 'json': 'JSON', 'jsonl': 'JSONL', 'csv': 'CSV 表格', 'memory': '记忆 / 知识文档'}
DEFAULT_EXCLUDES = ['**/.git/**', '**/node_modules/**', '**/input-secrets/**', '**/public-access/**']


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()


def validate_spec(value):
    if not isinstance(value, dict) or set(value) - {'name', 'connector', 'parser', 'resource', 'selection', 'purpose', 'enabled', 'lifecycle'}:
        raise InputError('来源包含未知字段')
    spec = copy.deepcopy(value)
    if not isinstance(spec.get('name'), str) or not 1 <= len(spec['name'].strip()) <= 120:
        raise InputError('来源名称应为 1–120 字')
    spec['name'] = spec['name'].strip()
    desc = CONNECTORS.get(spec.get('connector', ''))
    if desc is None:
        raise InputError('不支持的连接器')
    spec.setdefault('parser', desc['parsers'][0])
    if spec['parser'] not in desc['parsers']:
        raise InputError('该连接器不支持所选格式')
    spec.setdefault('purpose', 'evidence')
    if spec['purpose'] not in ('evidence', 'reference'):
        raise InputError('用途应为发现线索或参考状态')
    spec.setdefault('enabled', True)
    if type(spec['enabled']) is not bool:
        raise InputError('enabled 必须为布尔值')
    resource = spec.setdefault('resource', {})
    if not isinstance(resource, dict) or set(resource) - {f['key'] for f in desc['fields']}:
        raise InputError('资源配置包含未知字段')
    for f in desc['fields']:
        v = resource.setdefault(f['key'], f['default'])
        if f['type'] == 'number':
            if type(v) is not int or not 1 <= v <= (168 if f['key'] == 'horizon_hours' else 10):
                raise InputError(f['label'] + '超出允许范围')
        elif not isinstance(v, str) or len(v) > 2000 or (f['required'] and not v.strip()):
            raise InputError('请填写正确的' + f['label'])
        if f.get('choices') and v not in f['choices']:
            raise InputError('记录类型无效')
    selection = spec.setdefault('selection', {'mode': desc['modes'][0]})
    if not isinstance(selection, dict) or set(selection) - {'mode', 'lookback_hours', 'include', 'exclude', 'recursive', 'contains', 'filters'}:
        raise InputError('读取范围包含未知字段')
    if selection.get('mode') not in desc['modes']:
        raise InputError('此来源不支持所选时间范围')
    if spec['parser'] in ('codex', 'claude', 'fish') and selection.get('mode') != 'window':
        raise InputError('聊天来源应选择消息时间窗口')
    hours = selection.setdefault('lookback_hours', 48)
    if type(hours) is not int or not 1 <= hours <= 720:
        raise InputError('回看时间应为 1–720 小时')
    if spec['connector'] != 'local.files' and any(k in selection for k in ('include','exclude','recursive')):
        raise InputError('文件匹配规则只适用于本地文件来源')
    if spec['connector'] == 'local.files': selection.setdefault('recursive', True)
    if spec['connector'] == 'local.files' and type(selection['recursive']) is not bool:
        raise InputError('recursive 必须为布尔值')
    for key in ('include', 'exclude'):
        patterns = selection.setdefault(key, list(DEFAULT_EXCLUDES) if key=='exclude' else []) if spec['connector'] == 'local.files' else []
        if not isinstance(patterns, list) or len(patterns) > 30 or any(not isinstance(p, str) or not p or len(p) > 300 for p in patterns):
            raise InputError('文件匹配规则格式无效')
    selection.setdefault('contains', '')
    if not isinstance(selection['contains'], str) or len(selection['contains']) > 300:
        raise InputError('内容筛选应不超过 300 字')
    filters=selection.get('filters',[])
    if not isinstance(filters,list) or len(filters)>10: raise InputError('字段筛选最多 10 条')
    if filters and spec['connector'] not in ('feishu.sheets','feishu.bitable','feishu.tasks','feishu.calendar','dafeiyu.records'):
        raise InputError('该来源不支持结构化字段筛选')
    for condition in filters:
        if not isinstance(condition,dict) or set(condition)!={'field','op','value'} or condition['op'] not in ('eq','ne','in'):
            raise InputError('字段筛选格式无效')
        if not isinstance(condition['field'],str) or not 1<=len(condition['field'])<=120: raise InputError('筛选字段名称无效')
        values=condition['value'] if condition['op']=='in' else [condition['value']]
        if not isinstance(values,list) or not 1<=len(values)<=30 or any(not isinstance(v,str) or len(v)>300 for v in values):
            raise InputError('字段筛选值格式无效')
    lifecycle = spec.setdefault('lifecycle', {'mode': 'persistent'})
    if not isinstance(lifecycle, dict) or set(lifecycle) - {'mode', 'until', 'from'} or lifecycle.get('mode') not in ('persistent', 'until'):
        raise InputError('长期来源或限时来源的配置无效；仅本次请使用预览')
    for key in ('from', 'until'):
        if lifecycle.get(key):
            try:
                lifecycle[key] = parse_time(lifecycle[key]).isoformat(timespec='seconds')
            except (TypeError, ValueError, AttributeError):
                raise InputError('来源有效期必须是带时区的时间') from None
    if lifecycle['mode'] == 'until' and not lifecycle.get('until'):
        raise InputError('限时来源需要结束时间')
    if lifecycle.get('from') and lifecycle.get('until') and parse_time(lifecycle['from']) >= parse_time(lifecycle['until']):
        raise InputError('结束时间必须晚于开始时间')
    return spec


def validate_binding(value, spec):
    if not isinstance(value, dict) or set(value) - {'path', 'connection_id'}:
        raise InputError('本机绑定包含未知字段')
    binding = copy.deepcopy(value)
    if spec['connector'] == 'local.files':
        path = binding.get('path', '')
        if not isinstance(path, str) or len(path) > 4000 or not Path(path).expanduser().is_absolute():
            raise InputError('请选择当前服务能访问的文件或文件夹绝对路径')
        binding = {'path': str(Path(path).expanduser())}
    elif CONNECTORS[spec['connector']]['connection']:
        if not isinstance(binding.get('connection_id'), str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,120}', binding['connection_id']):
            raise InputError('请选择本机连接')
        binding = {'connection_id': binding['connection_id']}
    else:
        binding = {}
    return binding


def record(source, identity, text, *, kind='document', role='unknown', event_at=None, updated_at=None,
           locator='', fields=None, canonical_id=None, identity_quality='strong'):
    original = str(text)
    safe = clean(original)
    safe = re.sub(r'''(?i)((?:password|passwd|auth_code|client_secret|refresh_token|tunnel_?secret|private_?key)\s*["']?\s*[:=]\s*["']?)[^\s"',}]{6,}''',r'\1[已隐藏]',safe)
    safe = re.sub(r'-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----','[已隐藏私钥]',safe,flags=re.S)
    purpose = source['spec']['purpose']
    # Claude stores automatic compaction summaries in a user-role envelope.
    # Classify here as well as in the raw parser so cached messages are covered.
    if kind == 'message' and role == 'user' and safe.startswith(
            'This session is being continued from a previous conversation that ran out of context.'):
        kind, role, purpose = 'summary', 'system', 'reference'
    from ..execution.events import public_data
    return dict(record_id=digest([source['id'], str(identity)]), source_id=source['id'], source_revision=source['revision'],
                native_id=str(identity), canonical_id=canonical_id, identity_quality=identity_quality,
                record_version=digest([original, fields]), kind=kind, purpose=purpose,
                actor=role, text=safe, fields=public_data(fields or {}), event_at=event_at, updated_at=updated_at,
                observed_at=now(), locator=str(locator), truncated=len(original) > len(safe))
