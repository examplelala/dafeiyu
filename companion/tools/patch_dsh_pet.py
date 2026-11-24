"""Raise the vendored pet's chat timeout without touching its message limits.

The runtime directory is gitignored and can be replaced by an installer, so
this patch is idempotent and re-applied by the launcher on every start. If an
anchor is missing we refuse to guess and leave the file untouched.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = Path(os.environ.get('FISH_RUNTIME', ROOT / 'runtime'))
TARGET = RUNTIME / 'node_modules/dsh-pet/lib/standalone.js'

ANCHORS = (
    ('const TIMEOUT_MS = 6e4;', 'const TIMEOUT_MS = 15e4;'),
    ('timeoutMs: z.number().int().min(1e3).max(6e4),',
     'timeoutMs: z.number().int().min(1e3).max(15e4),'),
    # The /standalone-ai/settings payload is validated by this optional schema;
    # leaving it at 6e4 silently rejects the raised timeout.
    ('timeoutMs: z.number().int().min(1e3).max(6e4).optional()',
     'timeoutMs: z.number().int().min(1e3).max(15e4).optional()'),
)


def inspect(path=None):
    path = Path(path or TARGET)
    if not path.is_file():
        return {'ok': False, 'reason': 'missing', 'path': str(path)}
    text = path.read_text(encoding='utf-8')
    pending = [old for old, _ in ANCHORS if old in text]
    return {'ok': not pending, 'reason': 'pending' if pending else 'patched',
            'path': str(path), 'pending': pending}


def apply(path=None):
    path = Path(path or TARGET)
    if not path.is_file():
        return {'ok': False, 'reason': 'missing', 'path': str(path), 'changed': False}
    original = path.read_text(encoding='utf-8')
    text = original
    missing = []
    for old, new in ANCHORS:
        if old in text:
            text = text.replace(old, new)
        elif new not in text:
            missing.append(old)
    if missing:
        return {'ok': False, 'reason': 'anchor_missing', 'path': str(path),
                'changed': False, 'missing': missing}
    if text == original:
        return {'ok': True, 'reason': 'already_patched', 'path': str(path), 'changed': False}
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_text(text, encoding='utf-8')
    os.replace(temporary, path)
    return {'ok': True, 'reason': 'patched', 'path': str(path), 'changed': True}


def main(argv=None):
    parser = argparse.ArgumentParser(description='提高桌宠单次对话超时（幂等）')
    parser.add_argument('--check', action='store_true', help='只检查，不修改')
    parser.add_argument('--apply', action='store_true', help='写入补丁')
    parser.add_argument('--path', help='覆盖 standalone.js 路径（调试用）')
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args(argv)
    if not args.check and not args.apply:
        args.check = True
    result = inspect(args.path) if args.check else apply(args.path)
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        print(result.get('reason', ''))
    return 0 if result.get('ok') else 1


if __name__ == '__main__':
    raise SystemExit(main())
