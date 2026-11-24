"""Pure document parsers. They never import memories or execute file contents."""
import csv
import io
import json
import os
from pathlib import Path

from .contracts import InputError


TEXT_SUFFIXES = {'.md', '.markdown', '.txt', '.log', '.rst', '.org', '.json', '.jsonl', '.csv'}


def detect(path):
    path = Path(path)
    if path.is_dir():
        # Do not guess a mixed folder is a chat store from its directory name.
        candidates = []
        other = False
        visited = 0
        for folder, dirs, files in os.walk(path):
            dirs[:] = [d for d in dirs if d not in ('.git','node_modules','subagents','input-cache')]
            for name in files:
                visited += 1
                entry = Path(folder)/name
                if entry.suffix.lower() == '.jsonl': candidates.append(entry)
                elif entry.suffix.lower() in TEXT_SUFFIXES: other = True
                if len(candidates) >= 3 or visited >= 1000: break
            if len(candidates) >= 3 or visited >= 1000: break
        if not candidates or other:
            return 'text'
        formats = {detect(p) for p in candidates}
        return formats.pop() if len(formats) == 1 else 'text'
    if path.suffix.lower() == '.jsonl':
        with path.open('rb') as stream:
            for _ in range(5):
                raw = stream.readline(1024 * 1024)
                if not raw: break
                try: row = json.loads(raw)
                except ValueError: continue
                if isinstance(row, dict):
                    if row.get('type') in ('session_meta', 'response_item', 'turn_context'): return 'codex'
                    if row.get('sessionId') and row.get('type') in ('user', 'assistant'): return 'claude'
        return 'jsonl'
    return {'.json':'json', '.csv':'csv'}.get(path.suffix.lower(), 'text')


def decode(raw):
    if b'\x00' in raw:
        raise InputError('该文件不是受支持的 UTF-8/中文文本', 'UNSUPPORTED_FORMAT')
    for encoding in ('utf-8-sig', 'gb18030'):
        try: return raw.decode(encoding)
        except UnicodeDecodeError: pass
    raise InputError('无法识别文件编码', 'UNSUPPORTED_FORMAT')


def parse_document(raw, parser):
    text = decode(raw)
    if parser == 'json':
        return json.dumps(json.loads(text), ensure_ascii=False, indent=2)
    if parser == 'jsonl':
        rows = []
        for line in text.splitlines():
            if line.strip(): rows.append(json.loads(line))
        return '\n'.join(json.dumps(row, ensure_ascii=False) for row in rows)
    if parser == 'csv':
        return '\n'.join(json.dumps(row, ensure_ascii=False) for row in csv.DictReader(io.StringIO(text)))
    # Markdown/memory remain data. Headings and timestamps stay visible.
    return text
