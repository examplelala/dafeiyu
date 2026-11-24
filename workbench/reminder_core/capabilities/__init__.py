"""The only place that performs side effects on behalf of a caller.

A capability is a named, typed action with a risk level:

    L0  read only
    L1  local write (task, item, reminder) - run directly
    L2  external write (send a message, write a calendar) - needs confirmation

The registry is deliberately small. Adding an action means adding one module
and one line here; nothing else in the code base has to know about it.
"""
from dataclasses import dataclass
from typing import Callable


class CapabilityError(RuntimeError):
    pass


class ConfirmationRequired(CapabilityError):
    def __init__(self, name, summary):
        super().__init__("需要确认：" + summary)
        self.capability = name
        self.summary = summary


@dataclass(frozen=True)
class Capability:
    name: str
    level: str
    summary: str
    handler: Callable


@dataclass(frozen=True)
class Context:
    service: object
    repository: object
    store: object
    invocation: object = None
    communication: object = None


_REGISTRY = None


def _build():
    from . import items, message, remind, schedule, window_push
    return {
        "remind.create": Capability("remind.create", "L1", "在指定时间发一条提醒", remind.create),
        "task.schedule": Capability("task.schedule", "L1", "在指定时间查询或通知", schedule.create),
        "task.cancel": Capability("task.cancel", "L1", "取消一个定时任务", schedule.cancel),
        "task.delete": Capability("task.delete", "L1", "删除任务及其执行记录", schedule.delete_task),
        "schedule.create": Capability("schedule.create", "L1", "创建每日重复提醒", schedule.create_daily),
        "schedule.update": Capability("schedule.update", "L1", "修改定时计划的每日时刻", schedule.update_daily),
        "schedule.delete": Capability("schedule.delete", "L1", "删除一个定时计划", schedule.delete_schedule),
        "item.update": Capability("item.update", "L1", "标记事项完成、取消、改期、记录进展或恢复", items.update),
        "window.push": Capability("window.push", "L2", "推送本地窗口结果到小鱼", window_push.send),
        "message.send": Capability("message.send", "L2", "向本人发送飞书消息", message.send),
    }


def registry():
    global _REGISTRY
    if _REGISTRY is None:
        _REGISTRY = _build()
    return _REGISTRY


def describe():
    return [{"name": cap.name, "level": cap.level, "summary": cap.summary}
            for cap in registry().values()]


def get(name):
    try:
        return registry()[name]
    except KeyError:
        raise CapabilityError("没有这个能力：" + str(name)) from None


def execute(name, args, ctx, confirm=False):
    capability = get(name)
    if not isinstance(args, dict):
        raise CapabilityError("参数必须是 JSON 对象")
    if capability.level == "L2" and not confirm:
        raise ConfirmationRequired(name, capability.summary)
    return capability.handler(ctx, args)
