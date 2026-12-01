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
from urllib.parse import urlsplit, urlunsplit

from core import wsl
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
    if wsl.on_windows():
        return wsl.shell("exec " + shlex.join(command))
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


def _invoke(argv, run, timeout, *, input_text=None):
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
    if input_text is not None:
        kwargs['input'] = input_text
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
        error = envelope.get('error')
        if isinstance(error, dict) and error.get('type') == 'network' and not message_id:
            message = str(error.get('message') or '')
            # This CLI error identifies a failed TCP connection to the OAuth
            # token endpoint, before it can submit the message request.
            if ('https://accounts.feishu.cn/oauth/v3/token' in message
                    and 'dial tcp:' in message):
                raise SendError('飞书登录服务暂时无法连接，消息尚未发送，将稍后重试。')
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


def thread_store(config=None):
    from core.infrastructure.feishu_threads import FeishuThreads
    return FeishuThreads((config or {}).get('route_path') or config_path().with_name('feishu-chat.sqlite3'))


def card_navigation(metadata, config):
    """Use the configured public workbench for mobile links, never a loopback URL."""
    base = config.get('workbench_url')
    if base is None:
        path = Path(os.environ.get('FISH_WORKBENCH') or REPO/'workbench')/'public-access/config.json'
        try:
            hosts = json.loads(path.read_text(encoding='utf-8-sig')).get('hosts', [])
            valid = sorted(h for h in hosts if isinstance(h, str) and
                           re.fullmatch(r'[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?', h))
            base = 'https://' + valid[0] if valid else ''
        except (OSError, ValueError, TypeError):
            base = ''
    try:
        parsed_base = urlsplit(base or '')
        parsed = urlsplit(str(metadata.get('url') or ''))
        if parsed.username or parsed.password:
            return ''
        if parsed.scheme in ('http', 'https') and parsed.hostname not in ('127.0.0.1', 'localhost', '::1'):
            return parsed.geturl() if parsed.hostname else ''
        if parsed_base.scheme != 'https' or not parsed_base.hostname or parsed_base.username or parsed_base.password:
            return ''
        path = parsed.path if parsed.hostname in ('127.0.0.1', 'localhost', '::1') else '/fish' if metadata.get('kind') == 'direct' and not metadata.get('isolated') else '/'
        return urlunsplit((parsed_base.scheme, parsed_base.netloc, path or '/', parsed.query, parsed.fragment))
    except ValueError:
        return ''


def send_card(text, key='', *, metadata=None, message_id='', root_id='', run=None, config=None):
    from .feishu_cards import build_card
    if not isinstance(text, str) or not text.strip():
        raise SendError('卡片内容为空')
    config = config or load_config()
    if not config.get('enabled') or not config.get('chat_id'):
        raise SendError('飞书小鱼入口未启用，未发送')
    metadata = dict(metadata or {}, text=text)
    metadata.setdefault('origin_text', text)
    metadata.setdefault('created_at', dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).isoformat(timespec='seconds'))
    metadata['url'] = card_navigation(metadata, config)
    payload = json.dumps(build_card(text, metadata), ensure_ascii=False)
    if metadata.get('details') and (len(payload) > 12000 or len(payload.encode('utf-8')) > 27000):
        metadata.pop('details')  # Keep the original message intact; the button opens full evidence.
        payload = json.dumps(build_card(text, metadata), ensure_ascii=False)
    # Windows launches the CLI through wsl.exe; leave headroom under its argv limit.
    if len(payload) > 12000 or len(payload.encode('utf-8')) > 27000:
        raise SendError('卡片内容过长，请拆分后发送')
    routes = thread_store(config)  # Validate local persistence before external IO.
    if message_id:
        args = ['im', '+messages-reply', '--as', 'bot', '--message-id', message_id]
        if metadata.get('isolated'):
            args += ['--reply-in-thread']
    else:
        args = ['im', '+messages-send', '--as', 'bot', '--chat-id', config['chat_id']]
    args += ['--msg-type', 'interactive', '--content', payload]
    receipt = _call(args, key, run, config)
    try:
        routes.register(receipt.message_id, config['chat_id'], metadata, root_id)
    except Exception as exc:
        raise SendError('卡片已发送，但回复关联尚待核对', uncertain=True) from exc
    return receipt


def send_card_payload(card, key='', *, metadata=None, run=None, config=None):
    """Send a pre-built Card 2.0 payload; used by execution progress cards."""
    config = config or load_config()
    if not config.get('enabled') or not config.get('chat_id'):
        raise SendError('飞书小鱼入口未启用，未发送')
    payload = json.dumps(card, ensure_ascii=False)
    if len(payload) > 12000 or len(payload.encode('utf-8')) > 27000:
        raise SendError('卡片内容过长，请拆分后发送')
    routes = thread_store(config)  # Validate local persistence before external IO.
    args = ['im', '+messages-send', '--as', 'bot', '--chat-id', config['chat_id'],
            '--msg-type', 'interactive', '--content', payload]
    receipt = _call(args, key, run, config)
    try:
        routes.register(receipt.message_id, config['chat_id'], metadata or {}, receipt.message_id)
    except Exception as exc:
        raise SendError('卡片已发送，但回复关联尚待核对', uncertain=True) from exc
    return receipt


def update_card_payload(message_id, card, *, run=None, config=None):
    """Replace a message with a pre-built Card 2.0 payload via stdin."""
    config = config or load_config()
    if not config.get('enabled') or not re.fullmatch(r'om_[a-zA-Z0-9]+', message_id):
        raise SendError('卡片消息不存在或飞书未启用')
    payload = json.dumps({'content': json.dumps(card, ensure_ascii=False)}, ensure_ascii=False)
    args = ['api', 'PATCH', '/open-apis/im/v1/messages/' + message_id,
            '--as', 'bot', '--data', '-', '--json']
    result = _invoke(cli_command(config['profile'], args), run, 20, input_text=payload)
    envelope = envelope_from(result.stdout, result.stderr)
    if result.returncode or envelope.get('ok') is not True:
        raise SendError('卡片状态更新失败', uncertain=True)


def update_card(message_id, text, *, metadata, run=None, config=None):
    """Update a card in place; send nested JSON via stdin across Windows/WSL."""
    from .feishu_cards import build_card
    update_card_payload(message_id, build_card(text, metadata), run=run, config=config)
