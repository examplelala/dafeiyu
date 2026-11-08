"""Read-only source collection adapters."""
from __future__ import annotations
import os
import subprocess
import sys
import time
from .settings import BASE, now
from chat_history import HistoryService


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
