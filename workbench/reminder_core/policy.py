"""Pure reminder eligibility rules."""
import datetime as dt
import re
from .settings import parse_time

def validate_candidate(item, config, stamp):
    if not isinstance(item, dict):
        raise ValueError("候选事项必须是对象")
    for key in ("item_id", "title", "why_now", "source"):
        if not isinstance(item.get(key), str) or not item[key].strip():
            raise ValueError(f"缺少有效的 {key}")
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9:._-]{1,180}", item["item_id"]):
        raise ValueError("事项 ID 应为稳定的英文、数字和分隔符")
    if item["item_id"].startswith("test:") or "【测试】" in item["title"]:
        raise ValueError("忽略测试事项")
    if any(len(item[k]) > n for k, n in (("title", 300), ("why_now", 3000), ("source", 1500))):
        raise ValueError("候选文字过长")
    item = dict(item)
    if item.get("deadline"):
        deadline = parse_time(item["deadline"])
        item["deadline"] = deadline.isoformat(timespec="seconds")
    else:
        deadline = None
    if not item.get("notify_at"):
        return item, "仅保存事项，暂未安排提醒"
    notify = parse_time(item["notify_at"])
    item["notify_at"] = notify.isoformat(timespec="seconds")
    if notify < stamp + dt.timedelta(minutes=config["min_lead_minutes"]):
        return item, "提醒时间过近或已过去"
    if notify > stamp + dt.timedelta(hours=config["horizon_hours"]):
        return item, "超出本轮排程窗口，保留到后续检查"
    if not config["notify_start_hour"] <= notify.hour < config["notify_end_hour"]:
        return item, "提醒时间位于静默时段"
    if deadline and notify >= deadline:
        return item, "提醒时间不得晚于实际截止时间"
    return item, None
