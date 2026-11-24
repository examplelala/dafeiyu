"""Subprocess boundary shared by model and integration adapters."""
import os
import subprocess
from .settings import BASE


def command(args, timeout=180, env=None, input_text=None):
    p = subprocess.run(args, cwd=str(BASE), input=input_text, capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=timeout, env=env,
                       creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    if p.returncode:
        raise RuntimeError(f"子程序退出码 {p.returncode}：{(p.stderr or p.stdout)[-1600:]}")
    return p.stdout

