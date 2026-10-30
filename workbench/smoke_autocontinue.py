"""Opt-in, two-turn live check in a temporary directory/database, no Feishu calls."""
import json
import os
from pathlib import Path
import tempfile
from unittest.mock import patch
import urllib.request
import uuid

from store import Store
from reminder_core.autocontinue import AutoContinue, MODEL, run_loop


def main():
    # Use the installed gateway credential without copying it into the source tree.
    key = (Path(__file__).resolve().parent/'manager.key').read_text(encoding="utf-8-sig").strip()
    env = os.environ.copy()
    env.update(ANTHROPIC_BASE_URL="http://127.0.0.1:17864", ANTHROPIC_AUTH_TOKEN=key,
               ANTHROPIC_API_KEY=key, NO_PROXY="127.0.0.1,localhost", no_proxy="127.0.0.1,localhost",
               PYTHONIOENCODING="utf-8")
    base = Path(tempfile.mkdtemp(prefix="claude-autocontinue-smoke-"))
    manager = AutoContinue(Store(base / "test.sqlite3"))
    word = "NIGHT-" + uuid.uuid4().hex[:12]
    task = manager.create({"title": "同会话两轮验证", "cwd": str(base), "max_rounds": 2,
                           "interval_seconds": 1, "budget_usd": .3,
                           "prompt": "这是一个测试，不要使用任何工具或访问外部服务。请在本会话记住暗号 " + word + "，只回复‘已记住’。",
                           "continuation": "不要使用工具。上一条用户消息要求你记住的暗号是什么？只输出那个暗号。"})
    manager.start(task["id"])
    with patch("reminder_core.autocontinue.claude_environment", return_value=env):
        run_loop(manager, task["id"])
    current = manager.get(task["id"])
    turns = sorted(manager.snapshot()["turns"], key=lambda r: r["round"])
    report = {"model": MODEL, "session_id": current["session_id"], "status": current["status"],
              "rounds": current["rounds"], "same_session_memory": bool(turns and word in turns[-1]["result"]),
              "turns": [{"round": t["round"], "status": t["status"], "result": t["result"], "error": t["error"]} for t in turns],
              "logs": str(base)}
    print(json.dumps(report, ensure_ascii=False), flush=True)
    if current["status"] != "completed" or len(turns) != 2 or any(t["status"] != "completed" for t in turns) or not report["same_session_memory"]:
        raise RuntimeError("同会话两轮验证失败，见上方日志")


if __name__ == "__main__":
    main()
