"""Bounded declarative chart/diagram inputs; never accept executable options."""
import json
import math
import re
from urllib.parse import urlsplit

from .map_schema import text

CHART_KEYS = frozenset(('version', 'type', 'title', 'description', 'data_status', 'unit',
                        'x_label', 'y_label', 'labels', 'series', 'sources', 'queried_at',
                        'horizontal', 'stacked', 'area', 'related_artifact_id', 'references'))
DIAGRAM_TYPES = ('flowchart', 'graph', 'sequenceDiagram', 'classDiagram', 'stateDiagram-v2', 'mindmap')


def object_keys(value, allowed, label):
    if not isinstance(value, dict) or set(value) - set(allowed):
        raise ValueError(label + ' 格式错误或包含不支持的字段')


def validate_chart(data):
    object_keys(data, CHART_KEYS, '图表')
    try:
        encoded = json.dumps(data, ensure_ascii=False, allow_nan=False)
    except (ValueError, TypeError):
        raise ValueError('图表必须包含有效 JSON 数值') from None
    if len(encoded.encode()) > 128 * 1024:
        raise ValueError('图表不能超过 128 KB')
    if type(data.get('version', 1)) is not int or data.get('version', 1) != 1:
        raise ValueError('图表版本不支持')
    kind = data.get('type')
    if kind not in ('bar', 'line', 'pie', 'donut'):
        raise ValueError('图表 type 应为 bar、line、pie 或 donut')
    result = {'version': 1, 'type': kind}
    for key, limit in (('title', 120), ('description', 800), ('unit', 40),
                       ('x_label', 80), ('y_label', 80), ('queried_at', 80)):
        result[key] = text(data.get(key, ''), limit)
    status = data.get('data_status', 'observed')
    if status not in ('observed', 'derived', 'example', 'estimate'):
        raise ValueError('图表 data_status 不支持此值')
    result['data_status'] = status
    labels, series = data.get('labels'), data.get('series')
    if not isinstance(labels, list) or not 1 <= len(labels) <= 2000:
        raise ValueError('图表需要 1–2000 个分类标签')
    result['labels'] = [text(label, 120) for label in labels]
    if not isinstance(series, list) or not 1 <= len(series) <= 8 or len(series) * len(labels) > 2000:
        raise ValueError('图表最多 8 组序列、合计 2000 个数值位置')
    result['series'] = []
    for row in series:
        object_keys(row, ('name', 'values'), '序列')
        values = row.get('values')
        if not isinstance(values, list) or len(values) != len(labels):
            raise ValueError('序列数值与标签数量必须一致')
        if any(v is not None and (type(v) not in (int, float) or abs(v) > 1e15 or not math.isfinite(v)) for v in values):
            raise ValueError('数值必须是绝对值不超过 1e15 的有限数字或 null')
        result['series'].append({'name': text(row.get('name', ''), 80), 'values': values[:]})
    for flag in ('horizontal', 'stacked', 'area'):
        if flag in data and type(data[flag]) is not bool:
            raise ValueError(flag + ' 必须为布尔值')
        result[flag] = data.get(flag, False)
    if result['horizontal'] and kind != 'bar' or result['area'] and kind != 'line':
        raise ValueError('horizontal 仅用于 bar；area 仅用于 line')
    if result['stacked'] and not (kind == 'bar' or kind == 'line' and result['area']):
        raise ValueError('stacked 仅用于柱状图或面积图')
    if kind in ('pie', 'donut'):
        values = result['series'][0]['values']
        if len(series) != 1 or any(v is not None and v < 0 for v in values) or sum(v or 0 for v in values) <= 0:
            raise ValueError('饼图需要单组非负数值，且已知数值总和大于零')
    sources = data.get('sources', [])
    if not isinstance(sources, list) or len(sources) > 12:
        raise ValueError('图表来源最多 12 条')
    result['sources'] = []
    for source in sources:
        object_keys(source, ('label', 'url'), '来源')
        normalized = {'label': text(source.get('label', ''), 200)}
        if 'url' in source:
            url = text(source['url'], 2000)
            parsed = urlsplit(url)
            if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password or any(c.isspace() for c in url):
                raise ValueError('来源链接必须为无凭据的 HTTP/HTTPS 地址')
            normalized['url'] = url
        result['sources'].append(normalized)
    if 'related_artifact_id' in data:
        identifier = data['related_artifact_id']
        if not isinstance(identifier, str) or not re.fullmatch('[a-f0-9]{32}', identifier):
            raise ValueError('关联展示编号格式错误')
        result['related_artifact_id'] = identifier
    if 'references' in data:
        refs = data['references']
        if not isinstance(refs, list) or len(refs) != len(labels):
            raise ValueError('引用数量必须与标签一致')
        result['references'] = []
        for ref in refs:
            object_keys(ref, ('point_id', 'route_id'), '地点/路线引用')
            result['references'].append({k: text(v, 100) for k, v in ref.items()})
    return result


def validate_diagram(value):
    source = text(value, 16000).strip()
    lines = [line.strip() for line in source.splitlines() if line.strip() and not line.lstrip().startswith('%%')]
    if not lines or not re.match(r'^(?:' + '|'.join(re.escape(x) for x in DIAGRAM_TYPES) + r')(?:\s|;|$)', lines[0]):
        raise ValueError('图示支持流程、时序、类、状态及思维导图；不支持配置 frontmatter')
    if re.search(r'%%\s*\{|\b(?:click|href|link|image|icon|classDef|linkStyle|style)\b|https?\s*:|<|>', source, re.I):
        # Mermaid arrows contain >; permit only those ordinary arrow characters.
        checked = re.sub(r'(?:<\|?)?[-=.]+(?:\|?>{1,2})?', '', source)
        if re.search(r'%%\s*\{|\b(?:click|href|link|image|icon|classDef|linkStyle|style)\b|https?\s*:|<|>', checked, re.I):
            raise ValueError('图示不支持外部资源、HTML、交互链接或配置指令')
    if len(source.splitlines()) > 250 or source.count(';') > 250:
        raise ValueError('图示过大，请拆成几张小图')
    return source
