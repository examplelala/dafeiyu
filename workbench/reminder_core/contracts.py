"""Typed boundaries shared by task management, executors and delivery."""
from dataclasses import dataclass, field
from typing import Any, Protocol
import datetime as dt
import hashlib
import json
from urllib.parse import urlsplit

from .settings import TZ, parse_time


@dataclass(frozen=True)
class ExecutionResult:
    ok: bool
    payload: dict = field(default_factory=dict)
    error: str = ""
    retryable: bool = False
    cost_usd: float | None = None
    sources: dict = field(default_factory=dict)
    raw_output: str = ""


class Executor(Protocol):
    def execute(self, params: dict) -> ExecutionResult: ...


@dataclass(frozen=True)
class Notification:
    id: str
    text: str
    idempotency_key: str
    recipient: str | None = None
    metadata: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Receipt:
    message_id: str
    recipient: str


class Sender(Protocol):
    def resolve_self(self) -> str: ...
    def send(self, notification: Notification) -> Receipt: ...


def task_request(data, stamp=None, internal=False):
    """Normalize requests without collecting sources, invoking models or sending."""
    stamp = stamp or dt.datetime.now(TZ)
    if not isinstance(data, dict):
        raise ValueError("任务必须是 JSON 对象")
    fields = {"title", "action", "question", "sources", "text", "execute_at", "expires_at",
              "notify", "item_id", "request_key", "max_attempts", "apply"}
    if internal:
        fields |= {"overrides", "use_default", "mcd"}
    if set(data) - fields:
        raise ValueError("任务包含未知字段")
    title = data.get("title", "")
    if not isinstance(title, str) or not 1 <= len(title.strip()) <= 300:
        raise ValueError("请提供不超过 300 字的任务标题")
    action = data.get("action", "query")
    if action not in (("query", "notify", "scan", "mcd") if internal else ("query", "notify")):
        raise ValueError("任务类型应为 query 或 notify")
    requested = parse_time(data["execute_at"]) if data.get("execute_at") else stamp
    if requested < stamp - dt.timedelta(minutes=1):
        raise ValueError("执行时间不能在过去")
    due = requested.isoformat(timespec="seconds")
    expires = parse_time(data["expires_at"]) if data.get("expires_at") else requested + dt.timedelta(hours=24)
    if expires <= requested:
        raise ValueError("任务补跑截止时间必须晚于执行时间")
    notify = data.get("notify", action != "scan")
    if type(notify) is not bool:
        raise ValueError("notify 必须为布尔值")
    if action == "notify" and not notify:
        raise ValueError("通知任务必须启用发送")
    attempts = data.get("max_attempts", 2 if action in ("query", "scan", "mcd") else 1)
    if type(attempts) is not int or not 1 <= attempts <= 3:
        raise ValueError("重试次数应为 1–3")
    params = {}
    if action == "query":
        question = data.get("question", "")
        sources = data.get("sources")
        if not isinstance(question, str) or not 1 <= len(question.strip()) <= 3000:
            raise ValueError("请填写具体的查询问题")
        if not isinstance(sources, list) or not 1 <= len(sources) <= 5:
            raise ValueError("请提供 1–5 个公开信息来源链接")
        for url in sources:
            if not isinstance(url, str) or len(url) > 2000:
                raise ValueError("来源链接格式错误")
            parsed = urlsplit(url)
            if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
                raise ValueError("来源必须是公开 HTTP/HTTPS 链接")
            if parsed.hostname.lower() == "localhost":
                raise ValueError("查询来源不能是本机地址")
        params = {"question": question.strip(), "sources": sources}
    elif action == "notify":
        text = data.get("text", "")
        if not isinstance(text, str) or not 1 <= len(text.strip()) <= 6000:
            raise ValueError("请填写通知内容")
        params = {"text": text}
    elif action == "mcd":
        from mcd_check import validate_config
        params = {"mcd": validate_config(data.get('mcd'))}
    else:
        if type(data.get("apply", True)) is not bool:
            raise ValueError("apply 必须为布尔值")
        params = {"apply": data.get("apply", True), "overrides": data.get("overrides") or {}, "use_default": bool(data.get("use_default", False))}
    key = data.get("request_key")
    if key is not None and (not isinstance(key, str) or not 1 <= len(key) <= 200):
        raise ValueError("request_key 长度应为 1–200")
    return {"title": title.strip(), "action": action, "params": params,
            "execute_at": due, "expires_at": expires.isoformat(timespec="seconds"),
            "notify": notify, "item_id": data.get("item_id"), "request_key": key,
            "max_attempts": attempts, "ready": requested <= stamp}


def request_fingerprint(request):
    return hashlib.sha256(json.dumps({k: v for k, v in request.items() if k not in ("request_key", "ready")},
                                     ensure_ascii=False, sort_keys=True).encode()).hexdigest()
