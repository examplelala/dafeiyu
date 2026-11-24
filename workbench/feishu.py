#!/usr/bin/env python3
"""Thin Feishu adapter for the reminder planner.

All Feishu calls go through lark-cli inside WSL. This avoids PowerShell/shell
quoting problems and keeps the long commands in one place.

Commands:
  python feishu.py table [--compact]
  python feishu.py tasks [--compact]
  python feishu.py create --summary ... --description ... --due ... --key ...
  python feishu.py remind --task-id ...
  python feishu.py get --task-id ...
"""
import argparse
import csv
import datetime
import io
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

# Run standalone as a subprocess too, so make the repo root (for core.wsl) importable.
_ROOT = str(Path(__file__).resolve().parent.parent)
if _ROOT not in sys.path:
    sys.path.append(_ROOT)
from core import wsl as _wsl

SPREADSHEET = "TXPwswZcJhJEqKt5BzYcoNDXnfd"
SHEET = "TfarJO"
USER_OPEN_ID = "ou_8a27593537ddebfca1e83b65cacaf124"
CALENDAR_ID = "feishu.cn_mt3VltgmQK8cOccd4MRHhf@group.calendar.feishu.cn"
TZ = datetime.timezone(datetime.timedelta(hours=8))
ACTIVE = {"待补充", "面试中", "资料评审中", "已投递"}
JOB_FIELDS = ("serial", "company", "type", "batch", "city", "position", "submitted_at",
              "first_at", "first_result", "second_at", "second_result",
              "third_at", "third_result", "offer", "status", "note")
JOB_STATUSES = ("已投递", "笔试已答", "面试中", "资料评审中", "已挂", "简历挂",
                "无进展记录", "待补充", "已获 Offer")


def wsl(cmd, timeout=180, input_text=None):
    command = _wsl.shell(cmd)
    return subprocess.run(
        command,
        input=input_text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )


def run_json(cmd, timeout=180, input_text=None):
    proc = wsl(cmd, timeout, input_text)
    out = (proc.stdout or "").strip()
    try:
        return json.loads(out), proc
    except json.JSONDecodeError:
        return {
            "ok": False,
            "error": "invalid_json",
            "stdout": out[-2000:],
            "stderr": (proc.stderr or "")[-2000:],
            "returncode": proc.returncode,
        }, proc


def compact_table(raw):
    lines = [re.sub(r"^\[row=\d+\]\s?", "", ln) for ln in raw.splitlines()]
    rows = list(csv.reader(io.StringIO("\n".join(lines))))
    if not rows:
        print("投递表为空")
        return
    print("投递表活跃行（status 仅保留待补充/面试中/资料评审中/已投递）：")
    count = 0
    for idx, row in enumerate(rows[1:], start=2):
        if len(row) < 16:
            continue
        status = (row[14] or "").strip()
        if status not in ACTIVE:
            continue
        company = (row[1] or "").strip()
        position = (row[5] or "").strip()
        submitted = (row[6] or "").strip()
        i1 = f"{(row[7] or '').strip()}/{(row[8] or '').strip()}".strip("/")
        i2 = f"{(row[9] or '').strip()}/{(row[10] or '').strip()}".strip("/")
        i3 = f"{(row[11] or '').strip()}/{(row[12] or '').strip()}".strip("/")
        note = (row[15] or "").replace("\n", " ")[:1200]
        print(
            f"[r{idx}] {company} | {position} | {status} | 投递 {submitted} | "
            f"一面 {i1} | 二面 {i2} | 三面 {i3} | 备注 {note}"
        )
        count += 1
        if count >= 50:
            print("... 仅显示前 50 条")
            break
    if count == 0:
        print("无活跃行")


def compact_tasks(raw):
    data = json.loads(raw)
    if not data.get("ok"):
        raise RuntimeError("飞书任务查询失败：" + json.dumps(data.get("error"), ensure_ascii=False))
    items = ((data.get("data") or {}).get("items") or [])
    print("未完成的飞书任务：")
    count = 0
    for task in items:
        if task.get("completed_at") not in (None, "", "0", 0):
            continue
        if task.get("status") in ("done", "completed"):
            continue
        due = ((task.get("due") or {}).get("timestamp") or "0")
        try:
            due_s = datetime.datetime.fromtimestamp(int(due) / 1000, TZ).strftime("%Y-%m-%d %H:%M %z")
        except Exception:
            due_s = "无截止"
        desc = (task.get("description") or "").replace("\n", " ")[:1000]
        print(f"- {task.get('summary')} | guid={task.get('guid')} | due={due_s} | {desc}")
        count += 1
        if count >= 30:
            print("... 仅显示前 30 条")
            break
    if count == 0:
        print("无未完成任务")


def parse_annotated(raw):
    """Rows of an annotated CSV, each with its real 1-based sheet row number."""
    parts = re.split(r"(?m)^\[row=(\d+)\]\s?", raw)
    rows = []
    for index in range(1, len(parts), 2):
        try:
            cells = next(csv.reader(io.StringIO(parts[index + 1])), [])
        except csv.Error:
            cells = []
        rows.append({"row": int(parts[index]),
                     "cells": [str(cell or "").strip() for cell in cells]})
    return rows


def job_rows(raw):
    """Normalize the job tracker into readable records that keep real row numbers."""
    result = []
    for item in parse_annotated(raw):
        cells = item["cells"] + [""] * max(0, len(JOB_FIELDS) - len(item["cells"]))
        row = {"row": item["row"]}
        row.update({field: cells[index] for index, field in enumerate(JOB_FIELDS)})
        result.append(row)
    return result


def sheet_json(shortcut, flags="", input_text=None, timeout=120):
    command = ("lark-cli sheets " + shortcut
               + " --spreadsheet-token " + SPREADSHEET
               + " --as user " + flags + " --json")
    data, proc = run_json(command, timeout, input_text)
    if proc.returncode:
        raise RuntimeError((proc.stderr or "").strip()[-800:] or "飞书表格操作失败")
    if not data.get("ok"):
        raise RuntimeError("飞书表格操作失败：" + json.dumps(data.get("error"), ensure_ascii=False))
    return data


def tracker_raw():
    data = sheet_json("+csv-get", "--sheet-id " + SHEET)
    raw = (data.get("data") or {}).get("annotated_csv")
    if not isinstance(raw, str):
        raise RuntimeError("飞书表格响应缺少 annotated_csv")
    return raw


def tracker_rows(company="", status="", limit=60):
    rows = job_rows(tracker_raw())
    needle = str(company or "").strip().casefold()
    wanted = str(status or "").strip()
    selected = [row for row in rows
                if (row["company"] or row["position"]) and row["serial"] != "序号"
                and (not needle or needle in (row["company"] + " " + row["position"]).casefold())
                and (not wanted or row["status"] == wanted)]
    return selected[:max(1, min(int(limit or 60), 60))]


def set_cells(writes):
    """Write only the named cells: writes is [{'range': 'O12', 'values': [...]}]."""
    items = []
    for item in writes:
        values = [str(value) for value in item["values"]]
        items.append({"sheet_id": SHEET, "range": item["range"],
                      "cells": [[{"value": value} for value in values]]})
    if not items:
        return {"ok": True, "updated": 0}
    sheet_json("+cells-set", "--writes -", json.dumps(items, ensure_ascii=False))
    return {"ok": True, "updated": len(items)}


def insert_sheet_row(position):
    return sheet_json("+dim-insert",
                      "--sheet-id %s --position %d --count 1 --inherit-style before"
                      % (SHEET, int(position)))


def write_task_reminder(summary, description, due, key):
    """Create a Feishu task with a 0-minute reminder and read it back."""
    created, _ = run_json(
        "lark-cli task +create --as user "
        f"--summary {shlex.quote(summary)} "
        f"--description {shlex.quote(description)} "
        f"--assignee {USER_OPEN_ID} "
        f"--due {shlex.quote(due)} "
        f"--idempotency-key {shlex.quote(key)} --json")
    if not created.get("ok"):
        return {"ok": False, "stage": "create", "error": "飞书任务创建失败",
                "response": created}
    guid = (created.get("data") or {}).get("guid")
    if not guid:
        return {"ok": False, "stage": "create", "error": "飞书任务未返回编号"}

    reminded, _ = run_json(
        "lark-cli task +reminder --as user "
        f"--task-id {shlex.quote(guid)} --set 0 --json")
    readback, _ = run_json(
        "lark-cli task tasks get --as user "
        f"--task-guid {shlex.quote(guid)} --user-id-type open_id --format json")
    task = ((readback.get("data") or {}).get("task") or {}) if readback.get("ok") else {}
    reminders = task.get("reminders") or []
    has_zero = any(item.get("relative_fire_minute") == 0
                   for item in reminders if isinstance(item, dict))
    if not (readback.get("ok") and has_zero):
        return {"ok": False, "guid": guid, "stage": "readback",
                "error": "飞书任务提醒未能确认，请先核对任务状态",
                "create_ok": bool(created.get("ok")),
                "remind_ok": bool(reminded.get("ok")),
                "readback_ok": bool(readback.get("ok"))}
    return {"ok": True, "guid": guid, "due": task.get("due"),
            "reminders": reminders, "url": task.get("url")}


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)

    table = sub.add_parser("table")
    table.add_argument("--compact", action="store_true")

    tasks = sub.add_parser("tasks")
    tasks.add_argument("--compact", action="store_true")

    create = sub.add_parser("create")
    create.add_argument("--summary", required=True)
    create.add_argument("--description", required=True)
    create.add_argument("--due", required=True)
    create.add_argument("--key", required=True)

    remind = sub.add_parser("remind")
    remind.add_argument("--task-id", required=True)

    calendar = sub.add_parser("calendar")
    calendar.add_argument("--summary", required=True)
    calendar.add_argument("--description", required=True)
    calendar.add_argument("--due", required=True)
    calendar.add_argument("--key", required=True)

    get = sub.add_parser("get")
    get.add_argument("--task-id", required=True)

    sub.add_parser("agenda")

    args = parser.parse_args()

    if args.cmd == "table":
        raw_csv = tracker_raw()
        if args.compact:
            compact_table(raw_csv)
        else:
            sys.stdout.write(raw_csv)
        return 0

    if args.cmd == "tasks":
        items, token = [], None
        for page in range(20):
            cmd = "lark-cli task tasks list --as user --json --page-size 100"
            if token:
                cmd += " --page-token " + shlex.quote(token)
            data, proc = run_json(cmd)
            if proc.returncode or not data.get("ok"):
                raise RuntimeError("飞书任务查询失败：" + json.dumps(data.get("error"), ensure_ascii=False))
            payload = data.get("data") or {}
            items.extend(payload.get("items") or [])
            if not payload.get("has_more"):
                break
            token = payload.get("page_token")
            if not token:
                raise RuntimeError("飞书任务分页缺少 page_token")
        else:
            raise RuntimeError("飞书任务分页超过上限，未取得完整数据")
        raw = json.dumps({"ok": True, "data": {"items": items}}, ensure_ascii=False)
        if args.compact:
            compact_tasks(raw)
        else:
            sys.stdout.write(raw)
        return 0

    if args.cmd == "remind":
        data, _ = run_json(
            "lark-cli task +reminder --as user "
            f"--task-id {shlex.quote(args.task_id)} --set 0 --json"
        )
        print(json.dumps(data, ensure_ascii=False))
        return 0 if data.get("ok") else 1

    if args.cmd == "get":
        data, _ = run_json(
            "lark-cli task tasks get --as user "
            f"--task-guid {shlex.quote(args.task_id)} --user-id-type open_id --format json"
        )
        print(json.dumps(data, ensure_ascii=False))
        return 0 if data.get("ok") else 1

    if args.cmd == "agenda":
        start = datetime.datetime.now(TZ)
        hours = int(os.environ.get("REMINDER_HORIZON_HOURS", "72"))
        end = start + datetime.timedelta(hours=hours)
        proc = wsl(
            "lark-cli calendar +agenda --calendar-id " + shlex.quote(CALENDAR_ID)
            + " --as user --start " + shlex.quote(start.isoformat(timespec="seconds"))
            + " --end " + shlex.quote(end.isoformat(timespec="seconds")) + " --json",
            timeout=120,
        )
        try:
            data = json.loads((proc.stdout or "").strip())
        except json.JSONDecodeError:
            sys.stderr.write((proc.stderr or "")[-800:] or "agenda parse failed")
            return 1
        if proc.returncode or not data.get("ok"):
            sys.stderr.write("日历查询失败：" + json.dumps(data.get("error"), ensure_ascii=False))
            return 1
        payload = data.get("data")
        if isinstance(payload, dict):
            items = payload.get("items") or payload.get("events") or []
        elif isinstance(payload, list):
            items = payload
        else:
            items = []
        print(f"未来{hours}小时日历日程：")
        shown = 0
        for event in items:
            start_time = event.get("start_time") or {}
            when = start_time.get("datetime") or start_time.get("timestamp") or "?"
            description = (event.get("description") or "").replace("\n", " ")[:700]
            print(f"- {when} | {event.get('summary')} | {event.get('event_id')} | {description}")
            shown += 1
            if shown >= 20:
                print("... 仅显示前 20 条")
                break
        if shown == 0:
            print("无日程")
        return 0

    if args.cmd == "calendar":
        # Calendar events give a real server-side popup reminder. Keep the block
        # tiny and non-intrusive: 1 minute long, free/busy, private.
        start = datetime.datetime.fromisoformat(args.due)
        if start.tzinfo is None:
            raise ValueError("日历提醒时间必须包含时区")
        end = start + datetime.timedelta(minutes=1)
        body = {
            "summary": args.summary,
            "description": args.description,
            "start_time": {"timestamp": str(int(start.timestamp())), "timezone": "Asia/Shanghai"},
            "end_time": {"timestamp": str(int(end.timestamp())), "timezone": "Asia/Shanghai"},
            "reminders": [{"minutes": 0}],
            "free_busy_status": "free",
            "visibility": "private",
        }
        proc = wsl(
            "lark-cli calendar events create --calendar-id "
            + shlex.quote(CALENDAR_ID) + " --as user --idempotency-key "
            + shlex.quote(args.key) + " --data - --json",
            timeout=120,
            input_text=json.dumps(body, ensure_ascii=False),
        )
        try:
            data = json.loads((proc.stdout or "").strip())
        except json.JSONDecodeError:
            data = {
                "ok": False, "error": "invalid_json",
                "stdout": (proc.stdout or "")[-1000:], "stderr": (proc.stderr or "")[-1000:],
            }
        event = ((data.get("data") or {}).get("event") or {}) if data.get("ok") else {}
        reminders = event.get("reminders") or []
        ok = bool(data.get("ok")) and any(r.get("minutes") == 0 for r in reminders if isinstance(r, dict))
        print(json.dumps({
            "ok": ok,
            "event_id": event.get("event_id"),
            "start": event.get("start_time"),
            "end": event.get("end_time"),
            "reminders": reminders,
            "url": event.get("app_link"),
            "error": data.get("error"),
        }, ensure_ascii=False))
        return 0 if ok else 1

    if args.cmd == "create":
        result = write_task_reminder(args.summary, args.description, args.due, args.key)
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result.get("ok") else 1

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
