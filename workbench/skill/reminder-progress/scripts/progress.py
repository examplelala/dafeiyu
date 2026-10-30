"""Bridge to the installed reminder app, using its Windows execution lock."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys


def windows_path(path):
    value = str(path)
    if value.startswith("/mnt/") and len(value) > 7 and value[6] == "/":
        return value[5].upper() + ":/" + value[7:]
    return value


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    listing = sub.add_parser("list")
    listing.add_argument("--query", default="")
    update = sub.add_parser("update")
    update.add_argument("--input", required=True)
    update.add_argument("--apply", action="store_true")
    sub.add_parser("retry")
    args = parser.parse_args(argv)
    is_windows = os.name == "nt"
    home = Path(os.environ.get("REMINDER_APP_HOME", "F:/dafeiyu/workbench" if is_windows else "/mnt/f/dafeiyu/workbench"))
    app = home / "progress.py"
    if not app.exists():
        print(json.dumps({"ok": False, "error": "未找到已安装的提醒管家 progress.py"}, ensure_ascii=False))
        return 1
    python = sys.executable if is_windows else os.environ.get("REMINDER_WINDOWS_PYTHON", "/mnt/e/Python3.10/python.exe")
    command = [python, str(app) if is_windows else windows_path(app), args.command]
    text = None
    if args.command == "list":
        command += ["--query", args.query]
    elif args.command == "update":
        text = sys.stdin.read() if args.input == "-" else Path(args.input).read_text(encoding="utf-8-sig")
        json.loads(text)
        command += ["--input", "-"]
        if args.apply:
            command.append("--apply")
    env = os.environ | {"PYTHONIOENCODING": "utf-8"}
    result = subprocess.run(command, input=text, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900, env=env)
    sys.stdout.write(result.stdout or "")
    if result.stderr:
        sys.stderr.write(result.stderr)
    return result.returncode


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        raise SystemExit(1)
