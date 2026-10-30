"""Existing server-side Feishu reminder delivery adapter."""
from __future__ import annotations
import datetime as dt
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import uuid
from .settings import BASE, TZ, now, parse_time, validate_settings


def create_calendar(item, reservation):
    argv = [sys.executable, str(BASE / "feishu.py"), "calendar",
            "--summary", item["title"], "--description", reservation["description"],
            "--due", item["notify_at"], "--key", reservation["key"]]
    p = subprocess.run(argv, cwd=str(BASE), capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=180)
    try:
        result = json.loads(p.stdout)
    except ValueError:
        raise RuntimeError("飞书创建结果无法解析，需核对后处理：" + p.stderr[-600:])
    if not result.get("ok"):
        # A resource id or an unknown/transport error may mean the write happened.
        err = result.get("error") or {}
        safe_rejection = isinstance(err, dict) and err.get("type") in ("api", "validation", "authentication", "permission")
        ambiguous = result.get("event_id") or not safe_rejection
        return "uncertain" if ambiguous else "failed", result
    start = (result.get("start") or {}).get("timestamp")
    valid = (result.get("event_id") and start is not None and
             int(start) == int(parse_time(item["notify_at"]).timestamp()) and
             any(x.get("minutes") == 0 for x in result.get("reminders", []) if isinstance(x, dict)))
    return ("scheduled" if valid else "uncertain"), result
