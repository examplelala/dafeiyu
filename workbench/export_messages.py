"""Read recent messages by their own timestamps, not session file mtime."""
import datetime as dt
import json
from pathlib import Path
import sys

TZ = dt.timezone(dt.timedelta(hours=8))
KEYWORDS = ("提醒", "回头", "待办", "截止", "明天", "后天", "下周", "面试", "笔试", "考试", "别忘", "记得", "需要", "提交", "导师", "已经", "完成", "取消", "放弃", "不去", "不用", "签约", "offer", "预约")
META = ("提醒管家", "提醒系统", "run.ps1", "feishu.py", "17864", "开放事项管家", "模型网关")


def timestamp(obj):
    value = obj.get("timestamp")
    if not isinstance(value, str):
        return None
    try:
        stamp = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            return None
        return stamp.astimezone(TZ)
    except ValueError:
        return None


def messages(obj, kind):
    if kind == "codex":
        payload = obj.get("payload") or {}
        if obj.get("type") != "response_item" or payload.get("type") != "message":
            return []
        msg = payload
    else:
        if obj.get("isSidechain"):
            return []
        msg = obj.get("message") or {}
    if not isinstance(msg, dict) or msg.get("role") not in ("user", "assistant"):
        return []
    content = msg.get("content") or []
    if isinstance(content, str):
        content = [{"type": "text", "text": content}]
    return [(msg["role"], x["text"]) for x in content if isinstance(x, dict)
            and x.get("type") in ("text", "input_text", "output_text") and isinstance(x.get("text"), str)]


def export(kind, root, hours, max_chars, filtered=True, clock=None):
    clock = clock or dt.datetime.now(TZ)
    cutoff = clock - dt.timedelta(hours=hours)
    records = []
    # Modified time is an optimization only. Each exported message is then
    # checked using its own timestamp, including within long-running sessions.
    paths = sorted(Path(root).rglob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    for path in paths:
        if path.stat().st_mtime < cutoff.timestamp():
            continue
        with path.open(encoding="utf-8", errors="replace") as fh:
            for line in fh:
                try:
                    obj = json.loads(line)
                    if not isinstance(obj, dict):
                        continue
                    stamp = timestamp(obj)
                    if stamp is None or not cutoff <= stamp <= clock:
                        continue
                    for role, text in messages(obj, kind):
                        text = text.strip()
                        if not text or any(x in text.lower() for x in META):
                            continue
                        if filtered and not any(x in text.lower() for x in KEYWORDS):
                            continue
                        records.append((stamp, str(path), role, text[:2200]))
                except (ValueError, TypeError, KeyError):
                    continue
    records.sort(key=lambda r: r[0], reverse=True)
    selected, used, seen = [], 0, set()
    for stamp, path, role, text in records:
        identity = (stamp.isoformat(), role, text)
        if identity in seen:
            continue
        seen.add(identity)
        entry = f"[{stamp.isoformat(timespec='seconds')}] [{role}] {path}\n{text}\n"
        if used + len(entry) > max_chars:
            continue
        selected.append(entry)
        used += len(entry)
    return "\n".join(reversed(selected)) or "本时间范围未找到相关对话消息"


def main(kind):
    args = [x for x in sys.argv[1:] if x != "--filter"]
    hours = int(args[0]) if args else 48
    max_chars = int(args[1]) if len(args) > 1 else 14000
    root = Path.home() / (".codex/sessions" if kind == "codex" else ".claude/projects")
    print(export(kind, root, hours, max_chars, "--filter" in sys.argv))
