"""Read-only source collection adapters."""
from __future__ import annotations
import json
import os
import shlex
import subprocess
import sys
import time
from .settings import BASE, now
from chat_history import HistoryService
from core import wsl

# Read-only 163 IMAP script shared with 大小姐/白龙 (netease-mail skill, runs in WSL).
MAIL_SCRIPT = os.environ.get("REMINDER_MAIL_SCRIPT", "$HOME/.codex/skills/netease-mail/scripts/mail.py")
MAIL_ACCOUNTS = (("primary", "主邮箱"), ("secondary", "备用邮箱"))
MAIL_BODY_CHARS = 1500
MAIL_LIMIT = 40


def mail_command(account, days):
    args = ["--account", account, "search", "--days", str(days), "--include-body",
            "--max-chars", str(MAIL_BODY_CHARS), "--limit", str(MAIL_LIMIT), "--scan-limit", "300"]
    return wsl.shell('exec python3 "%s" %s' % (MAIL_SCRIPT, shlex.join(args)))


def format_mail(label, days, data):
    emails = data.get("emails") or []
    complete = data.get("complete") is True and len(emails) < MAIL_LIMIT
    lines = [f"### {label}：最近 {days} 天收件箱 {len(emails)} 封" + ("" if complete else "（可能未读全，不能据此断定没有某封邮件）")]
    for mail in emails:
        body = " ".join(str(mail.get("body") or "").split())
        lines.append(f"- [{mail.get('date', '')}] 发件人 {mail.get('from', '')} | 主题 {mail.get('subject', '')}"
                     + ("（正文已截断）" if mail.get("body_truncated") else ""))
        if body:
            lines.append("  正文：" + body)
    return "\n".join(lines), {"ok": True, "count": len(emails), "complete": complete}


def collect_mail(config):
    days = int(config.get("mail_lookback_days", 0))
    if days <= 0:
        return {}, []
    sources, parts = {}, []
    for account, label in MAIL_ACCOUNTS:
        key = "mail_" + account
        try:
            data = json.loads(command(mail_command(account, days), timeout=150))
            text, status = format_mail(label, days, data)
            sources[key] = status | {"chars": len(text), "captured_at": now()}
            parts.append(text)
        except Exception as exc:
            sources[key] = {"ok": False, "error": str(exc)[:500], "captured_at": now()}
            parts.append(f"### {label}\n该邮箱读取失败，不等于没有新邮件。")
    return sources, ["## mail\n" + "\n\n".join(parts)]


def command(args, timeout=180, env=None, input_text=None):
    p = subprocess.run(args, cwd=str(BASE), input=input_text, capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=timeout, env=env,
                       creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    if p.returncode:
        raise RuntimeError(f"子程序退出码 {p.returncode}：{(p.stderr or p.stdout)[-1600:]}")
    return p.stdout

def collect(config):
    sources, sections = {}, []
    jobs = [
        ("tracker", [sys.executable, str(BASE / "feishu.py"), "table", "--compact"]),
        ("tasks", [sys.executable, str(BASE / "feishu.py"), "tasks", "--compact"]),
        ("calendar", [sys.executable, str(BASE / "feishu.py"), "agenda"]),
    ]
    for name, argv in jobs:
        try:
            output = command(argv, timeout=240, env=os.environ | {"REMINDER_HORIZON_HOURS": str(config["horizon_hours"])})
            sources[name] = {"ok": True, "chars": len(output), "captured_at": now()}
            sections.append(f"## {name}\n{output}")
        except Exception as exc:
            sources[name] = {"ok": False, "error": str(exc), "captured_at": now()}
            sections.append(f"## {name}\n该数据源查询失败，不等于没有事项。")
    mail_sources, mail_sections = collect_mail(config)
    sources.update(mail_sources)
    sections.extend(mail_sections)
    history = None
    try:
        history = HistoryService(BASE)
        # Wait for this run's incremental scan; do not consume a background scan
        # that may still be indexing. Both modules share the exact same window.
        history.refresh()
        end = time.time()
        for module in ('codex','claude'):
            result = history.recent(module,hours=config['lookback_hours'],until=end)
            sources[module] = {k:v for k,v in result.items() if k not in ('text','messages','conversations')}
            sources[module].update(chars=len(result['text']),captured_at=now(),adapter='unified-history')
            sections.append(f"## {module}\n{result['text']}")
    except Exception as exc:
        for module in ('codex','claude'):
            if module not in sources:
                sources[module] = {'ok':False,'error':str(exc),'captured_at':now(),'adapter':'unified-history'}
                sections.append(f"## {module}\n历史读取失败，不等于没有事项，也不能据此认定已完成。")
    finally:
        if history is not None:
            history.close()
    return sources, "\n\n".join(sections)
