"""Read-only source collection adapters."""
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
    args = [str(config["lookback_hours"]), "14000", "--filter"]
    export_path = (BASE / "export_codex.py").as_posix()
    if os.name == "nt":
        export_path = "/mnt/" + export_path[0].lower() + export_path[2:]
    codex = (["wsl.exe", "-d", os.environ.get("REMINDER_WSL_DISTRO", "Ubuntu"), "-u", os.environ.get("REMINDER_WSL_USER", "karl"), "--exec", "python3",
              export_path] if os.name == "nt"
             else [sys.executable, str(BASE / "export_codex.py")])
    jobs += [("codex", codex + args),
             ("claude", [sys.executable, str(BASE / "export_claude.py")] + args)]
    for name, argv in jobs:
        try:
            output = command(argv, timeout=240, env=os.environ | {"REMINDER_HORIZON_HOURS": str(config["horizon_hours"])})
            sources[name] = {"ok": True, "chars": len(output), "captured_at": now()}
            sections.append(f"## {name}\n{output}")
        except Exception as exc:
            sources[name] = {"ok": False, "error": str(exc), "captured_at": now()}
            sections.append(f"## {name}\n该数据源查询失败，不等于没有事项。")
    return sources, "\n\n".join(sections)
