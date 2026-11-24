"""Read local note files into long-term memory entries.

Nothing is written until ``--apply``; every import keeps a backup first.
Adapters are deliberately small and line-based: no YAML dependency, and the
original file is never modified.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
from pathlib import Path
import re
import shutil
import sys

if __package__:
    from . import memory_store
    from .common import DATA
else:
    import memory_store
    from common import DATA

ADAPTERS = ('claude-memory', 'memo-lines', 'workbuddy-sections', 'agents-md')
MAX_SOURCE_BYTES = 2 * 1024 * 1024

_KEYWORDS = (
    ('job', ('求职', 'offer', '秋招', '校招', '面试', '岗位', '简历', '公司', '银行')),
    ('project', ('项目', '论文', '实验', '仓库', '代码', '系统', '工作台', '部署')),
    ('preference', ('偏好', '喜欢', '不喜欢', '习惯', '风格', '希望', '讨厌', '语音')),
    ('person', ('老师', '同学', '朋友', '家人', '同事', '联系人', '导师', '邮箱')),
    ('reference', ('技能', '工具', 'mcp', '链接', '地址', '文档', '笔记', '插件', '域名')),
    ('rule', ('规则', '必须', '不要', '禁止', '要求', '只能', '务必')),
    ('feedback', ('之前', '教训', '纠正', '改进', '上次')),
    ('profile', ('我是', '我的', '本人', '学校', '专业', '年级')),
)


def _data():
    if __package__:
        from . import common
    else:
        import common
    return common.DATA


def _category(text, fallback='other'):
    lowered = text.lower()
    for category, words in _KEYWORDS:
        if any(word in lowered for word in words):
            return category
    return fallback


def _title(text, limit=60):
    return ' '.join(str(text).split())[:limit]


def _read(path):
    path = Path(path)
    if not path.is_file() or path.stat().st_size > MAX_SOURCE_BYTES:
        return ''
    try:
        return path.read_text(encoding='utf-8-sig')
    except (OSError, UnicodeError):
        return ''


def _frontmatter(text):
    """Return (fields, body) for a leading ``---`` block, without a YAML lib."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != '---':
        return {}, text
    fields = {}
    for index, line in enumerate(lines[1:], 1):
        if line.strip() == '---':
            return fields, '\n'.join(lines[index + 1:]).strip()
        key, sep, value = line.partition(':')
        if sep:
            fields[key.strip().lower()] = value.strip().strip('"\'')
    return {}, text.strip()


def _bullets(text):
    """Yield (heading, line) for content lines; headings are context only."""
    heading = ''
    fenced = False
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith('```'):
            fenced = not fenced
            continue
        if fenced or not line:
            continue
        if line.startswith('#'):
            heading = line.lstrip('#').strip()
            continue
        if line.startswith(('<!--', '-->', '---', '===')):
            continue
        yield heading, re.sub(r'^(?:[-*+]|\d+[.)])\s+', '', line).strip()


def claude_memory(path):
    root = Path(path)
    files = sorted(root.glob('*.md')) if root.is_dir() else [root]
    rows = []
    for file in files:
        if file.name.upper() == 'MEMORY.MD':
            continue
        text = _read(file)
        if not text:
            continue
        fields, body = _frontmatter(text)
        if not body:
            continue
        kind = (fields.get('type') or '').lower()
        category = {'user': 'profile', 'feedback': 'feedback', 'project': 'project',
                    'reference': 'reference'}.get(kind, _category(body + ' ' + fields.get('name', '')))
        rows.append({'category': category,
                     'title': fields.get('name') or _title(body),
                     'text': body,
                     'source': 'claude-memory',
                     'source_path': str(file)})
    return rows


def memo_lines(path):
    root = Path(path)
    files = sorted(root.glob('*.md')) if root.is_dir() else [root]
    rows = []
    for file in files:
        for heading, line in _bullets(_read(file)):
            if len(line) < 4:
                continue
            rows.append({'category': _category(heading + ' ' + line),
                         'title': _title(line),
                         'text': line,
                         'source': 'memo-lines',
                         'source_path': str(file)})
    return rows


def workbuddy_sections(path):
    root = Path(path)
    files = sorted(root.glob('*.md')) if root.is_dir() else [root]
    rows = []
    for file in files:
        for heading, line in _bullets(_read(file)):
            if len(line) < 4:
                continue
            rows.append({'category': _category(heading + ' ' + line),
                         'title': _title(line),
                         'text': (heading + '：' if heading else '') + line,
                         'source': 'workbuddy-sections',
                         'source_path': str(file)})
    return rows


def agents_md(path):
    root = Path(path)
    files = sorted(root.glob('AGENTS.md')) if root.is_dir() else [root]
    rows = []
    for file in files:
        text = _read(file)
        if not text:
            continue
        for heading, line in _bullets(text):
            if len(line) < 4:
                continue
            rows.append({'category': 'rule',
                         'title': _title(line),
                         'text': (heading + '：' if heading else '') + line,
                         'source': 'agents-md',
                         'source_path': str(file)})
    return rows


ADAPTER_FUNCTIONS = {
    'claude-memory': claude_memory,
    'memo-lines': memo_lines,
    'workbuddy-sections': workbuddy_sections,
    'agents-md': agents_md,
}


def detect(path):
    root = Path(path)
    if root.is_file() and root.name.upper() == 'AGENTS.MD':
        return 'agents-md'
    if root.is_dir() and any(root.glob('*.md')):
        files = list(root.glob('*.md'))
        if any(_read(file).lstrip().startswith('---') for file in files):
            return 'claude-memory'
        # A sectioned MEMORY.md without frontmatter is WorkBuddy-style, not a
        # flat memo file; keep heading context when classifying its bullets.
        if any(file.name.upper() == 'MEMORY.MD' for file in files):
            return 'workbuddy-sections'
        return 'memo-lines'
    if root.is_file() and root.name.upper() == 'MEMORY.MD':
        return 'workbuddy-sections'
    return 'memo-lines'


def collect(sources, kind=None):
    rows, errors = [], []
    for source in sources:
        path = Path(source).expanduser()
        if not path.exists():
            errors.append('%s：来源不存在' % source)
            continue
        adapter = kind or detect(path)
        if adapter not in ADAPTER_FUNCTIONS:
            errors.append('%s：未知来源类型 %s' % (source, adapter))
            continue
        try:
            rows.extend(ADAPTER_FUNCTIONS[adapter](path))
        except OSError as exc:
            errors.append('%s：%s' % (source, exc))
    return rows, errors


def backup():
    source = _data() / 'memory.json'
    if not source.exists():
        return ''
    folder = _data() / 'memory-backups'
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / (dt.datetime.now().strftime('%Y%m%d-%H%M%S-%f') + '.json')
    shutil.copy2(source, target)
    return str(target)


def preview(rows, limit=20):
    counts = {}
    for row in rows:
        counts[row['category']] = counts.get(row['category'], 0) + 1
    lines = ['共读取 %d 条候选记忆：' % len(rows)]
    lines += ['  %s：%d' % (memory_store.CATEGORIES[key], counts[key])
              for key in memory_store.CATEGORY_ORDER if counts.get(key)]
    for row in rows[:limit]:
        lines.append('  - [%s] %s' % (memory_store.CATEGORIES.get(row['category'], '其他'), row['title']))
    if len(rows) > limit:
        lines.append('  … 其余 %d 条未在预览中列出' % (len(rows) - limit))
    return '\n'.join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description='导入本机笔记到小鱼的长期记忆')
    parser.add_argument('--source', action='append', required=True, help='文件或目录，可重复')
    parser.add_argument('--type', choices=ADAPTERS, help='来源类型；省略时自动识别')
    parser.add_argument('--apply', action='store_true', help='真正写入；默认只看预览')
    parser.add_argument('--replace', action='store_true',
                        help='刷新本次读取文件的已有条目；其他文件和小鱼对话记下的记忆会保留')
    parser.add_argument('--update', action='store_true',
                        help='来源文件里的同名条目正文变化时原地更新，不新增副本')
    parser.add_argument('--limit', type=int, default=20, help='预览条数')
    parser.add_argument('--json', action='store_true', help='输出 JSON')
    args = parser.parse_args(argv)

    rows, errors = collect(args.source, args.type)
    for error in errors:
        print(error, file=sys.stderr)
    if not rows:
        print('没有可导入的记忆。' + ('' if not errors else '请检查上面的错误。'), file=sys.stderr)
        return 1
    if not args.apply:
        print(preview(rows, max(1, args.limit)))
        print('\n这是预览，未写入。确认后加 --apply。')
        return 0

    saved = backup()
    result = memory_store.save_entries(rows, replace=args.replace, update=args.update)
    payload = {'added': result['added'], 'updated': result['updated'], 'skipped': result['skipped'],
               'total': result['total'], 'backup': saved, 'errors': errors}
    if args.json:
        print(json.dumps(payload, ensure_ascii=False))
    else:
        print('已新增 %d 条，更新 %d 条，跳过 %d 条，当前共 %d 条。'
              % (result['added'], result['updated'], result['skipped'], result['total']))
        if saved:
            print('原记忆已备份：' + saved)
    return 0 if result['added'] or result['updated'] or result['skipped'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
