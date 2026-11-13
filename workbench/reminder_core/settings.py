"""Shared settings and UTC+8 time utilities, with no I/O."""
import datetime as dt
from pathlib import Path
import re

BASE = Path(__file__).resolve().parents[1]
TZ = dt.timezone(dt.timedelta(hours=8))
DEFAULTS = {
    "enabled": True,
    "model": "cn:deepseek-v4.1-flash",
    "fallback_enabled": True,
    "fallback_models": ["cn:glm-5.3-flash", "cn:hy4-preview"],
    "lookback_hours": 48,
    "mail_lookback_days": 3,
    "max_per_run": 2,
    "daily_limit": 2,
    "notify_start_hour": 9,
    "notify_end_hour": 21,
    "horizon_hours": 72,
    "min_lead_minutes": 60,
    "budget_usd": 3.0,
}


def now():
    return dt.datetime.now(TZ).isoformat(timespec="seconds")

def parse_time(value):
    value = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if value.tzinfo is None:
        raise ValueError("时间必须包含时区，例如 +08:00")
    return value.astimezone(TZ)

def validate_settings(values):
    if not isinstance(values, dict) or set(values) - set(DEFAULTS):
        raise ValueError("配置包含未知字段")
    result = dict(values)
    for key, value in values.items():
        if key in ("enabled", "fallback_enabled"):
            if type(value) is not bool:
                raise ValueError(key + " 必须为布尔值")
        elif key == "model":
            if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_./:@+-]{1,120}", value):
                raise ValueError("模型名称格式不正确")
        elif key == "fallback_models":
            if not isinstance(value,list) or len(value)>2 or any(not isinstance(m,str) or not re.fullmatch(r"cn:[A-Za-z0-9_.+-]{1,115}",m) for m in value):
                raise ValueError("备用模型最多两个，必须使用 cn: 前缀和准确模型名")
            if len(set(value))!=len(value):
                raise ValueError("备用模型不能重复")
        elif key == "budget_usd":
            if type(value) not in (int, float) or not 0.01 <= value <= 100:
                raise ValueError("单轮预算应为 0.01–100 美元")
        else:
            limits = {
                "lookback_hours": (1, 720), "mail_lookback_days": (0, 14), "max_per_run": (1, 20),
                "daily_limit": (1, 30), "notify_start_hour": (0, 23),
                "notify_end_hour": (1, 24), "horizon_hours": (1, 168),
                "min_lead_minutes": (15, 1440),
            }
            lo, hi = limits[key]
            if type(value) is not int or not lo <= value <= hi:
                raise ValueError(f"{key} 应为 {lo}–{hi} 的整数")
    merged = DEFAULTS | result
    if merged["fallback_enabled"] and merged["model"] in merged["fallback_models"]:
        raise ValueError("主模型不能重复出现在备用模型中")
    if merged["notify_start_hour"] >= merged["notify_end_hour"]:
        raise ValueError("通知开始时刻必须早于结束时刻")
    if merged["min_lead_minutes"] >= merged["horizon_hours"] * 60:
        raise ValueError("最短提前时间必须小于排程窗口")
    return result
