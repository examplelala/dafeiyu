"""Feishu bot channel.

All personal outbound text goes through the bound 1:1 chat of the "xiaoyu"
lark-cli profile. The binding lives in companion/data/feishu-chat.json so the
pet and the workbench share one source of truth.
"""
import datetime as dt
import hashlib
import json
import os
import re
import shlex
import subprocess
from pathlib import Path

from core.contracts import Receipt
from .base import SendError

REPO = Path(__file__).resolve().parents[2]
PROFILE_RE = re.compile(r"[A-Za-z0-9_.-]+")


def config_path():
    return Path(os.environ.get("FISH_DATA") or (REPO / "companion" / "data")) / "feishu-chat.json"


def load_config(path=None):
    """Read the shared binding. A missing file means disabled, not broken."""
    path = Path(path) if path else config_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {"enabled": False, "profile": "", "chat_id": "", "sender_id": ""}
    except ValueError as exc:
        raise SendError("飞书小鱼入口配置无法解析：" + str(exc)[:200]) from None
    if not isinstance(raw, dict):
        raise SendError("飞书小鱼入口配置格式不对")
    config = {"enabled": raw.get("enabled") is True,
              "profile": str(raw.get("profile") or ""),
              "chat_id": str(raw.get("chat_id") or ""),
              "sender_id": str(raw.get("sender_id") or "")}
    if config["enabled"]:
        if not PROFILE_RE.fullmatch(config["profile"]):
            raise SendError("飞书小鱼入口配置不完整：profile")
        if not config["chat_id"].startswith("oc_"):
            raise SendError("飞书小鱼入口配置不完整：chat_id")
    return config


def cli_command(profile, args):
    command = ["lark-cli", "--profile", profile, *args]
    if os.name == "nt":
        return ["wsl.exe", "-d", "Ubuntu", "-u", "karl", "--exec", "bash", "-lc",
                "exec " + shlex.join(command)]
    return command


def envelope_from(stdout, stderr):
    """Parse the CLI JSON envelope even when wsl.exe prefixes stderr noise."""
    for raw in (stdout, stderr):
        raw = raw or ""
        start = raw.find("{")
        while start != -1:
            try:
                value = json.loads(raw[start:])
            except ValueError:
                start = raw.find("{", start + 1)
                continue
            if isinstance(value, dict):
                return value
            start = raw.find("{", start + 1)
    raise RuntimeError("feishu_reply_unparseable")


def _idempotency(key):
    return hashlib.sha256(("fish:" + str(key)).encode()).hexdigest()[:40]


def _invoke(argv, run, timeout):
    kwargs = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": timeout,
        "env": os.environ | {"LARKSUITE_CLI_NO_UPDATE_NOTIFIER": "1",
                             "LARKSUITE_CLI_NO_SKILLS_NOTIFIER": "1"},
    }
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    return (run or subprocess.run)(argv, **kwargs)


def _error(envelope):
    return json.dumps(envelope.get("error") or {}, ensure_ascii=False)[:500]


def _message_id(envelope):
    body = envelope.get("data") or {}
    value = body.get("message_id") or (body.get("message") or {}).get("message_id")
    return value if isinstance(value, str) and value else ""


def _call(args, key, run, config, timeout=45):
    config = config or load_config()
    if not config.get("enabled") or not config.get("chat_id"):
        raise SendError("飞书小鱼入口未启用，未发送")
    if key:
        args += ["--idempotency-key", _idempotency(key)]
    args += ["--json"]
    try:
        process = _invoke(cli_command(config["profile"], args), run, timeout)
    except subprocess.TimeoutExpired as exc:
        raise SendError("发送超时，结果待核对", uncertain=True) from exc
    # Once the CLI has run, an unreadable response cannot prove the send failed.
    try:
        envelope = envelope_from(process.stdout, process.stderr)
        message_id = _message_id(envelope)
    except (RuntimeError, ValueError, TypeError, AttributeError) as exc:
        raise SendError("发送响应无法解析，结果待核对", uncertain=True) from exc
    if process.returncode or envelope.get("ok") is not True:
        raise SendError(_error(envelope) or "飞书拒绝了这次发送", uncertain=True)
    if not message_id:
        raise SendError("发送响应未返回消息 ID，结果待核对", uncertain=True)
    return Receipt("feishu", message_id,
                   dt.datetime.now().astimezone().isoformat(timespec="seconds"))


def send_text(text, key="", run=None, config=None):
    if not isinstance(text, str) or not text.strip():
        raise SendError("通知内容为空")
    config = config or load_config()
    args = ["im", "+messages-send", "--as", "bot", "--chat-id",
            config.get("chat_id", ""), "--text", text.strip()[:1800]]
    return _call(args, key, run, config)


def reply_text(message_id, text, key="", run=None, config=None):
    if not isinstance(text, str) or not text.strip():
        raise SendError("回复内容为空")
    config = config or load_config()
    args = ["im", "+messages-reply", "--as", "bot", "--message-id",
            message_id, "--text", text.strip()[:1800]]
    return _call(args, key, run, config)


def reply_markdown(message_id, text, key="", run=None, config=None):
    """Reply as a Feishu post converted from Markdown by lark-cli."""
    if not isinstance(text, str) or not text.strip():
        raise SendError("回复内容为空")
    config = config or load_config()
    args = ["im", "+messages-reply", "--as", "bot", "--message-id",
            message_id, "--markdown", text.strip()[:1800]]
    return _call(args, key, run, config)
