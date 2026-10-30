"""Pure helpers for user-configured daily check times.

Kept free of IO so it can be unit-tested and later moved to core/domain.
"""
import datetime as dt
import re

MAX_TIMES = 8
TIME_RE = re.compile(r"([01]?\d|2[0-3]):([0-5]\d)")


def parse_times(value):
    """Accept "03:00, 12:00" or ["03:00", "12:00"]; return sorted HH:MM strings."""
    if isinstance(value, str):
        parts = [part for part in re.split(r"[,，;；\s]+", value.strip()) if part]
    elif isinstance(value, (list, tuple)):
        parts = [str(part).strip() for part in value if str(part).strip()]
    else:
        raise ValueError("检查时刻格式不正确")
    result = []
    for part in parts:
        match = TIME_RE.fullmatch(part)
        if not match:
            raise ValueError("时刻格式应为 HH:MM，例如 03:00")
        result.append("%02d:%s" % (int(match.group(1)), match.group(2)))
    result = sorted(set(result))
    if not 1 <= len(result) <= MAX_TIMES:
        raise ValueError("请设置 1–%d 个检查时刻" % MAX_TIMES)
    return result


def as_pairs(times):
    return [(int(value[:2]), int(value[3:])) for value in times]


def slots_on(day, times):
    return [day.replace(hour=h, minute=m, second=0, microsecond=0) for h, m in as_pairs(times)]


def latest_slot(now, times):
    """Most recent slot at or before ``now`` (yesterday's last if none today)."""
    candidates = slots_on(now, times)
    past = [value for value in candidates if value <= now]
    if past:
        return max(past)
    yesterday = now - dt.timedelta(days=1)
    return max(slots_on(yesterday, times))


def next_slot(now, times):
    """First slot strictly after ``now``."""
    candidates = slots_on(now, times)
    future = [value for value in candidates if value > now]
    if future:
        return min(future)
    return min(slots_on(now + dt.timedelta(days=1), times))
