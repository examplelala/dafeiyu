"""Legacy reminder application workflow and business decisions."""
from __future__ import annotations
import datetime as dt
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import uuid
from store import BASE, TZ, Store, execution_lock, now, parse_time, validate_settings

from .sources import collect
from .model_adapter import model_plan
from .policy import validate_candidate
from .calendar_delivery import create_calendar
from . import cadence

def reserve(store, item, run_id, config, stamp):
    """Atomically enforce dedup and per-notification-day frequency limits."""
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        state = db.execute("SELECT status FROM items WHERE item_id=?", (item["item_id"],)).fetchone()
        if state and state["status"] != "open":
            return None, "事项已经完成或忽略"
        target = parse_time(item["notify_at"])
        day = target.date().isoformat()
        existing = [dict(r) for r in db.execute(
            "SELECT * FROM reminders WHERE item_id=? AND status IN "
            "('scheduled','legacy','creating','uncertain')", (item["item_id"],))]
        # Past reminders are history, not an active reservation. Same-target-day
        # reminders still block duplicates, as does any reminder in the future.
        blocking = next((r for r in existing
                         if parse_time(r["notify_at"]) >= stamp or r["notify_at"][:10] == day), None)
        if blocking:
            return None, "已有提醒记录" + ("，创建结果待核对，未自动重建" if blocking["status"] in ("creating", "uncertain") else "")
        reason = cadence.refusal(db, item["item_id"], target, "calendar", stamp, item.get("deadline"))
        if reason:
            return None, reason
        count = db.execute("SELECT count(*) FROM reminders WHERE substr(notify_at,1,10)=? "
                           "AND status IN ('scheduled','legacy','creating','uncertain')", (day,)).fetchone()[0]
        if count >= config["daily_limit"]:
            return None, "目标日期已达到每日提醒上限"
        key = str(uuid.uuid5(uuid.NAMESPACE_URL, "personal-reminder:" + item["item_id"] + ":" + day))
        row = db.execute("SELECT * FROM reminders WHERE idempotency_key=?", (key,)).fetchone()
        rid = row["id"] if row else str(uuid.uuid4())
        description = "为什么现在：" + item["why_now"] + "\n来源：" + item["source"] + "\nitem_id：" + item["item_id"]
        db.execute("INSERT INTO reminders(id,item_id,run_id,idempotency_key,title,description,notify_at,"
                   "created_at,updated_at,status) VALUES(?,?,?,?,?,?,?,?,?,'creating') "
                   "ON CONFLICT(idempotency_key) DO UPDATE SET run_id=excluded.run_id,title=excluded.title,"
                   "description=excluded.description,notify_at=excluded.notify_at,updated_at=excluded.updated_at,"
                   "status='creating',error=''",
                   (rid, item["item_id"], run_id, key, item["title"], description,
                    item["notify_at"], now(), now()))
        return {"id": rid, "key": key, "description": description}, None

def process_plan(store, run_id, plan, config, apply, stamp=None, create_fn=create_calendar):
    stamp = stamp or dt.datetime.now(TZ)
    result = {"candidates": [], "created": [], "skipped": [], "errors": [], "state_updates": []}
    for update in plan.get("state_updates", []):
        if (not isinstance(update, dict) or update.get("status") not in ("completed", "dismissed")
                or not isinstance(update.get("evidence"), str) or not update["evidence"].strip()
                or not isinstance(update.get("item_id"), str)):
            result["errors"].append("无效的事项状态更新")
            continue
        from progress import record_progress
        try:
            recorded = record_progress(store, {
                "item_id": update["item_id"],
                "action": "complete" if update["status"] == "completed" else "cancel",
                "evidence": update["evidence"], "source": "nightly-scan",
                "observed_at": update.get("observed_at"),
            }, apply=apply, origin="scan", stamp=stamp)
            result["state_updates"].append(recorded)
        except Exception as exc:
            result["errors"].append({"item_id": update["item_id"], "error": str(exc)})
    scheduled = 0
    for candidate in plan["candidates"]:
        try:
            item, reason = validate_candidate(candidate, config, stamp)
            result["candidates"].append(item)
            with store.connect() as db:
                existing = db.execute("SELECT status,not_before FROM items WHERE item_id=?", (item["item_id"],)).fetchone()
                if existing and (existing["status"] != "open" or
                                 (existing["not_before"] and parse_time(existing["not_before"]) > stamp)):
                    reason = "用户已完成、取消或暂缓该事项"
            if apply and not store.upsert_item(item, run_id):
                reason = "事项已完成或已忽略"
            if reason:
                result["skipped"].append({"item_id": item["item_id"], "reason": reason})
                continue
            if not apply:
                # Read-only preview uses the same frequency and dedup rules.
                with store.connect() as db:
                    target_day = parse_time(item["notify_at"]).date().isoformat()
                    existing = any(
                        parse_time(row["notify_at"]) >= stamp or row["notify_at"][:10] == target_day
                        for row in db.execute(
                            "SELECT notify_at FROM reminders WHERE item_id=? AND status IN "
                            "('scheduled','legacy','creating','uncertain')", (item["item_id"],))
                    )
                    reason = None if existing else cadence.refusal(
                        db, item["item_id"], parse_time(item["notify_at"]), "calendar", stamp, item.get("deadline"))
                if existing or reason:
                    result["skipped"].append({"item_id": item["item_id"], "reason": "已有提醒记录" if existing else reason})
                continue
            if scheduled >= config["max_per_run"]:
                result["skipped"].append({"item_id": item["item_id"], "reason": "已达到单轮上限，事项已保存"})
                continue
            reservation, reason = reserve(store, item, run_id, config, stamp)
            if reason:
                result["skipped"].append({"item_id": item["item_id"], "reason": reason})
                continue
            scheduled += 1
            response = {}
            try:
                status, response = create_fn(item, reservation)
                error = "" if status == "scheduled" else json.dumps(response, ensure_ascii=False)
            except Exception as exc:
                status, error = "uncertain", str(exc)
            with store.connect() as db:
                db.execute("UPDATE reminders SET status=?,resource_id=?,url=?,error=?,updated_at=? WHERE id=?",
                           (status, response.get("event_id"), response.get("url"), error, now(), reservation["id"]))
            if status == "scheduled":
                result["created"].append({"item_id": item["item_id"], "event_id": response.get("event_id"), "notify_at": item["notify_at"]})
            else:
                result["errors"].append({"item_id": item["item_id"], "status": status, "error": error})
        except Exception as exc:
            result["errors"].append({"item_id": candidate.get("item_id") if isinstance(candidate, dict) else None, "error": str(exc)})
    return result

def run(apply=False, trigger="manual", overrides=None, use_default=False):
    """Compatibility entry; the same task service and executor now do the work."""
    from .repository import TaskRepository
    from .task_service import TaskService
    from .worker import Worker
    store = Store()
    store.import_legacy(BASE)
    repository = TaskRepository(store)
    service = TaskService(repository)
    task = service.create({"title": "检查待办", "action": "scan", "apply": apply,
                           "notify": False, "overrides": overrides or {}, "use_default": use_default},
                          origin=trigger, internal=True)
    Worker(repository, service).run_ready(limit=1, task_id=task["id"])
    final = repository.get(task["id"])
    run_id = final["result"].get("legacy_run_id")
    return (0 if final["status"] == "completed" else 1), run_id
