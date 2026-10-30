"""Bridge query task requests to the installed Windows reminder application."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list")
    create = sub.add_parser("create")
    create.add_argument("--input", required=True)
    create.add_argument("--apply", action="store_true")
    create.add_argument("--run-ready", action="store_true")
    cancel = sub.add_parser("cancel")
    cancel.add_argument("--task-id", required=True)
    cancel.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    win = os.name == "nt"
    home = Path(os.environ.get("REMINDER_APP_HOME", "F:/dafeiyu/workbench" if win else "/mnt/f/dafeiyu/workbench"))
    script = home / "tasks.py"
    if not script.exists():
        raise ValueError("未找到已安装的 tasks.py")
    path = str(script)
    if not win and path.startswith("/mnt/"):
        path = path[5].upper() + ":/" + path[7:]
    python = sys.executable if win else os.environ.get("REMINDER_WINDOWS_PYTHON", "/mnt/e/Python3.10/python.exe")
    command = [python, path, args.command]
    text = None
    if args.command == "create":
        text = sys.stdin.read() if args.input == "-" else Path(args.input).read_text(encoding="utf-8-sig")
        json.loads(text)
        command += ["--input", "-"]
        if args.run_ready:
            command.append("--run-ready")
    elif args.command == "cancel":
        command += ["--task-id", args.task_id]
    if getattr(args, "apply", False):
        command.append("--apply")
    result = subprocess.run(command, input=text, capture_output=True, text=True, encoding="utf-8", errors="replace",
                            timeout=60, env=os.environ | {"PYTHONIOENCODING": "utf-8"})
    sys.stdout.write(result.stdout or "")
    sys.stderr.write(result.stderr or "")
    return result.returncode


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        raise SystemExit(1)
