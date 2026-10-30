"""Idempotent mutations of this app's own Feishu reminder resources."""
import json
import re
import shlex

from feishu import CALENDAR_ID, wsl
from store import parse_time


class SyncError(RuntimeError):
    def __init__(self, message, blocked=False):
        super().__init__(message)
        self.blocked = blocked


def call(args, body=None):
    proc = wsl(" ".join(shlex.quote(str(x)) for x in ["lark-cli"] + args), timeout=120,
               input_text=None if body is None else json.dumps(body, ensure_ascii=False))
    raw = (proc.stdout or "").strip() or (proc.stderr or "").strip()
    try:
        data = json.loads(raw)
    except ValueError:
        raise SyncError("飞书响应无法解析，稍后通过回读再核对") from None
    if proc.returncode or not data.get("ok"):
        error = data.get("error") or {}
        blocked = proc.returncode == 10 or (isinstance(error, dict) and error.get("type") == "confirmation")
        raise SyncError(json.dumps(error, ensure_ascii=False), blocked=blocked)
    return data.get("data") or {}


def owned(resource, item_id):
    text = resource.get("description") or resource.get("description_rich") or ""
    return bool(re.search(r"item_id\s*[:：]\s*" + re.escape(item_id) + r"(?=\s|$|[；;，,])", text))


def sync_reminder(row, operation, target_at=None):
    resource_id = row.get("resource_id")
    if not resource_id:
        if operation != "schedule":
            raise SyncError("创建结果不确定且没有资源 ID，需要先核对对应提醒", blocked=True)
        from runner import create_calendar
        state, response = create_calendar(
            {"title": row["title"], "notify_at": target_at},
            {"key": row["idempotency_key"], "description": row["description"]})
        if state != "scheduled":
            raise SyncError("新提醒创建尚未确认：" + json.dumps(response, ensure_ascii=False))
        return {"resource_id": response["event_id"], "url": response.get("url")}

    if row["resource_type"] == "calendar":
        flags = ["--calendar-id", CALENDAR_ID, "--event-id", resource_id, "--as", "user", "--json"]
        resource = call(["calendar", "events", "get"] + flags).get("event") or {}
        if not owned(resource, row["item_id"]) or resource.get("recurrence"):
            raise SyncError("日程归属标记不匹配或为重复日程，未修改", blocked=True)
        if resource.get("status") == "cancelled":
            if operation == "mute":
                return {}
            raise SyncError("原日程已经取消，需要人工核对后再安排", blocked=True)
        if operation == "mute":
            if not resource.get("reminders"):
                return {}
            body = {"reminders": []}
        else:
            target = int(parse_time(target_at).timestamp())
            original_start = int(resource["start_time"]["timestamp"])
            duration = int(resource["end_time"]["timestamp"]) - original_start
            if not 0 < duration <= 86400:
                raise SyncError("原提醒时长异常，未修改", blocked=True)
            if original_start == target and any(x.get("minutes") == 0 for x in resource.get("reminders", [])):
                return {"url": resource.get("app_link")}
            body = {"start_time": {"timestamp": str(target), "timezone": "Asia/Shanghai"},
                    "end_time": {"timestamp": str(target + duration), "timezone": "Asia/Shanghai"},
                    "reminders": [{"minutes": 0}]}
        call(["calendar", "events", "patch"] + flags + ["--data", "-"], body)
        confirmed = call(["calendar", "events", "get"] + flags).get("event") or {}
        if not confirmed or not owned(confirmed, row["item_id"]):
            raise SyncError("日历回读未返回对应资源，未确认同步成功")
        if operation == "mute":
            valid = not confirmed.get("reminders")
        else:
            valid = (confirmed.get("start_time", {}).get("timestamp") == str(target)
                     and confirmed.get("end_time", {}).get("timestamp") == str(target + duration)
                     and any(x.get("minutes") == 0 for x in confirmed.get("reminders", [])))
        if not valid:
            raise SyncError("飞书日历更新回读尚未确认")
        return {"url": confirmed.get("app_link")}

    if row["resource_type"] == "task":
        flags = ["--as", "user", "--task-guid", resource_id, "--json"]
        resource = call(["task", "tasks", "get"] + flags).get("task") or {}
        if not owned(resource, row["item_id"]) or resource.get("repeat_rule"):
            raise SyncError("任务归属标记不匹配或为重复任务，未修改", blocked=True)
        finished = resource.get("completed_at") not in (None, "", 0, "0") or resource.get("status") == "done"
        if operation == "mute":
            if finished or not resource.get("reminders"):
                return {}
            call(["task", "+reminder", "--as", "user", "--task-id", resource_id, "--remove", "--json"])
        else:
            if finished:
                raise SyncError("飞书任务已完成，未自动重新打开该任务", blocked=True)
            target = str(int(parse_time(target_at).timestamp() * 1000))
            due = resource.get("due") or {}
            if due.get("timestamp") == target and any(x.get("relative_fire_minute") == 0 for x in resource.get("reminders", [])):
                return {"url": resource.get("url")}
            call(["task", "+update", "--as", "user", "--task-id", resource_id, "--due", target_at, "--json"])
            call(["task", "+reminder", "--as", "user", "--task-id", resource_id, "--set", "0", "--json"])
        confirmed = call(["task", "tasks", "get"] + flags).get("task") or {}
        if not confirmed or not owned(confirmed, row["item_id"]):
            raise SyncError("任务回读未返回对应资源，未确认同步成功")
        valid = (not confirmed.get("reminders") if operation == "mute" else
                 (confirmed.get("due", {}).get("timestamp") == target and
                  any(x.get("relative_fire_minute") == 0 for x in confirmed.get("reminders", []))))
        if not valid:
            raise SyncError("飞书任务更新回读尚未确认")
        return {"url": confirmed.get("url")}
    raise SyncError("未知提醒资源类型，未执行", blocked=True)
