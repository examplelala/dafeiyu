"""Create and inspect immediate or scheduled tasks from JSON."""
import argparse
import json
from pathlib import Path
import sys

from runtime import application_components
from reminder_core.contracts import task_request
from core.contracts import InvocationContext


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
    app = application_components(launch_ready=False)
    repository, service = app.repository, app.tasks
    if args.command == "list":
        output = {"tasks": repository.rows("work_tasks"), "notifications": repository.rows("work_notifications")}
    elif args.command == "create":
        raw = sys.stdin.read() if args.input == "-" else Path(args.input).read_text(encoding="utf-8-sig")
        data = json.loads(raw)
        if not args.apply:
            output = {"preview": True, "task": task_request(data)}
        else:
            task = app.create_task(data, InvocationContext('skill'))
            output = {"task": task}
            if args.run_ready and task["status"] == "ready":
                from runtime import kick_worker
                output["worker_pid"] = kick_worker(repository)
    else:
        task = repository.get(args.task_id)
        if task is None:
            raise ValueError("任务不存在")
        output = {"task": app.invoke('task.cancel', {'task_id':args.task_id}, InvocationContext('skill')) if args.apply else task, "preview": not args.apply}
    print(json.dumps({"ok": True, **output}, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        raise SystemExit(1)
