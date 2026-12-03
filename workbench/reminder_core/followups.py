"""Turn planner follow-ups into ordinary delayed tasks.

Pure validation plus a thin creation wrapper: the planner may propose at most
MAX_PER_RUN actions per run, and Python decides whether they are acceptable.
"""
import datetime as dt
import os
import re
import uuid
from urllib.parse import urlsplit

from .settings import parse_time
from . import cadence

MAX_PER_RUN = 2
MIN_LEAD = dt.timedelta(minutes=5)
FIELDS = {"kind", "at", "title", "text", "question", "sources", "item_id", "deliver_at", "deadline"}


def _title_key(value):
    return re.sub(r"[\s:：,，。.!！?？;；‘’“”\"'（）()\[\]【】《》<>/\\|_-]+", "", value or "")


def _infer_item_id(title, candidates):
    """Link an omitted follow-up id only when one candidate is unambiguous."""
    target = _title_key(title)
    if len(target) < 8 or not isinstance(candidates, list):
        return None
    matches = {}
    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue
        item_id, candidate_title = candidate.get("item_id"), candidate.get("title")
        if not isinstance(item_id, str) or not item_id or not isinstance(candidate_title, str):
            continue
        other = _title_key(candidate_title)
        prefix = os.path.commonprefix([target, other])
        if other and (target in other or other in target or
                      (len(prefix) >= 8 and len(prefix) / min(len(target), len(other)) >= 0.6)):
            matches[item_id] = candidate_title
    return next(iter(matches)) if len(matches) == 1 else None


def _one(raw, config, stamp):
    if not isinstance(raw, dict):
        raise ValueError("后续安排必须是对象")
    if set(raw) - FIELDS:
        raise ValueError("后续安排包含未知字段")
    kind = raw.get("kind")
    if kind not in ("remind", "search", "research"):
        raise ValueError("kind 只能是 remind、search 或 research")
    title = raw.get("title")
    if not isinstance(title, str) or not 1 <= len(title.strip()) <= 300:
        raise ValueError("标题长度不合适")
    at = parse_time(raw.get("at") or "")
    if at < stamp + MIN_LEAD:
        raise ValueError("时间太近或已经过去")
    if at > stamp + dt.timedelta(hours=int(config["horizon_hours"])):
        raise ValueError("超出排程范围")
    if not int(config["notify_start_hour"]) <= at.hour < int(config["notify_end_hour"]):
        raise ValueError("位于静默时段")
    item = {"kind": kind, "at": at.isoformat(timespec="seconds"), "title": title.strip()}
    for field in ('deliver_at', 'deadline'):
        if raw.get(field):
            if kind != 'research':
                raise ValueError('交付与跟进截止时间仅用于资料查询')
            item[field] = parse_time(raw[field]).isoformat(timespec='seconds')
    if kind == "remind":
        text = raw.get("text")
        if not isinstance(text, str) or not 1 <= len(text.strip()) <= 600:
            raise ValueError("提醒内容长度不合适")
        item["text"] = text.strip()
    else:
        question = raw.get("question")
        if not isinstance(question, str) or not 1 <= len(question.strip()) <= 1000:
            raise ValueError("查询问题长度不合适")
        sources = raw.get("sources")
        if kind == 'research' and sources is None:
            sources = []
        if not isinstance(sources, list) or len(sources) > 5 or (kind == 'search' and not sources):
            raise ValueError("需要 1–5 个来源链接")
        clean = []
        for url in sources:
            if kind == 'research':
                if not isinstance(url, str) or not url.strip() or len(url) > 2000:
                    raise ValueError('资料路径或链接格式错误')
                clean.append(url.strip())
                continue
            parsed = urlsplit(url if isinstance(url, str) else "")
            if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
                raise ValueError("来源必须是公开 HTTP/HTTPS 链接")
            if parsed.hostname.lower() == "localhost":
                raise ValueError("来源不能是本机地址")
            clean.append(url.strip())
        item.update(question=question.strip(), sources=clean)
    item_id = raw.get("item_id")
    if item_id:
        if not isinstance(item_id, str) or len(item_id) > 180:
            raise ValueError("item_id 不合适")
        item["item_id"] = item_id
    return item


def validate(items, config, stamp, limit=MAX_PER_RUN):
    if items is None:
        return [], []
    if not isinstance(items, list):
        return [], [{"index": None, "reason": "followups 必须是数组"}]
    accepted, skipped, seen = [], [], set()
    for index, raw in enumerate(items):
        try:
            item = _one(raw, config, stamp)
            key = (item["kind"], item["at"], item["title"].lower())
            if key in seen:
                raise ValueError("同一轮里重复的安排")
            seen.add(key)
            if len(accepted) >= limit:
                raise ValueError("每轮最多接受 %d 条后续安排" % limit)
            accepted.append(item)
        except Exception as exc:
            skipped.append({"index": index, "reason": str(exc)[:200]})
    return accepted, skipped


def request_for(item):
    key = "followup:" + str(uuid.uuid5(uuid.NAMESPACE_URL, "|".join([
        item["kind"], item["at"], item["title"], item.get("item_id", "")])))
    if item["kind"] == "remind":
        return {"title": item["title"], "action": "notify", "text": item["text"],
                "execute_at": item["at"], "notify": True, "max_attempts": 1,
                "item_id": item.get("item_id"), "request_key": key}
    if item['kind'] == 'research':
        return {'title': item['title'], 'question': item['question'], 'sources': item['sources'],
                'execute_at': item['at'], 'item_id': item.get('item_id', ''), 'request_key': key,
                **{field:item[field] for field in ('deliver_at','deadline') if field in item}}
    return {"title": item["title"], "action": "query", "question": item["question"],
            "sources": item["sources"], "execute_at": item["at"], "notify": True,
            "max_attempts": 2, "item_id": item.get("item_id"), "request_key": key}


def say_request(run_id, text, stamp):
    """One immediate notification, idempotent per run and wording."""
    if not isinstance(text, str) or not 1 <= len(text.strip()) <= 600:
        raise ValueError("现在说的话长度不合适")
    body = text.strip()[:600]
    key = "say:" + str(uuid.uuid5(uuid.NAMESPACE_URL, "say|%s|%s" % (run_id, body)))
    return {"title": "现在提醒你", "action": "notify", "text": body,
            "execute_at": stamp.isoformat(timespec="seconds"), "notify": True,
            "max_attempts": 1, "request_key": key}


def create(service, items, config, stamp, limit=MAX_PER_RUN, candidates=None):
    """Create delayed tasks through TaskService; duplicates return the first one."""
    accepted, skipped = validate(items, config, stamp, limit)
    for item in accepted:
        if not item.get("item_id"):
            item["item_id"] = _infer_item_id(item["title"], candidates)
        if not item.get("item_id"):
            item.pop("item_id", None)
    created = []
    for item in accepted:
        try:
            if item['kind'] == 'research':
                from .autocontinue import AutoContinue
                from .research import create as create_research
                manager = AutoContinue(service.store)
                if item.get('item_id'):
                    with service.store.connect() as db:
                        previous = db.execute("SELECT id FROM auto_tasks WHERE task_kind='research' AND research_item_id=? AND status IN ('running','waiting_user') LIMIT 1", (item['item_id'],)).fetchone()
                    if previous:
                        skipped.append({'at': item['at'], 'reason': '该事项已有资料查询在跟进'})
                        continue
                task = create_research(manager, request_for(item))
                created.append({'task_id': task['id'], 'kind': 'research', 'at': item['at'], 'title': item['title'], 'status': task['status']})
                continue
            action = "notify" if item["kind"] == "remind" else "query"
            if action == "notify" and item.get("item_id"):
                with service.repository.store.connect() as db:
                    reason = cadence.refusal(db, item["item_id"], parse_time(item["at"]), "message", stamp)
                if reason:
                    skipped.append({"at": item["at"], "reason": reason})
                    continue
            if item.get("item_id") and service.repository.find_open_task(item["item_id"], action, item["at"][:10]):
                skipped.append({"at": item["at"], "reason": "同一天已有同类安排"})
                continue
            task = service.create(request_for(item), origin="scan", internal=True)
            created.append({"task_id": task["id"], "kind": item["kind"],
                            "at": item["at"], "title": item["title"],
                            "status": task["status"]})
        except Exception as exc:
            skipped.append({"at": item["at"], "reason": str(exc)[:200]})
    return {"created": created, "skipped": skipped}
