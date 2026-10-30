"""Update known items from explicit user feedback, without another model call."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
from pathlib import Path
import sys
import uuid

from reminder_sync import SyncError, sync_reminder
from store import BASE, Store, TZ, execution_lock, now, parse_time

ACTIONS = {"complete", "cancel", "postpone", "progress", "reopen"}
ACTIVE_REMINDERS = {"scheduled", "legacy", "creating", "uncertain"}


def normalize(payload, origin="skill", stamp=None):
    stamp = stamp or dt.datetime.now(TZ)
    if not isinstance(payload, dict):
        raise ValueError("进展请求必须是 JSON 对象")
    allowed = {"item_id", "action", "evidence", "source", "observed_at", "request_key", "notify_at", "not_before", "deadline"}
    if set(payload) - allowed:
        raise ValueError("进展请求包含未知字段")
    p = dict(payload)
    for key in ("item_id", "evidence", "source"):
        if not isinstance(p.get(key), str) or not p[key].strip():
            raise ValueError(f"缺少 {key}")
        if len(p[key]) > (4000 if key == "evidence" else 1500):
            raise ValueError(f"{key} 过长")
    if p.get("action") not in ACTIONS:
        raise ValueError("未知进展动作")
    if origin == "scan" and (p["action"] not in ("complete", "cancel") or not p.get("observed_at")):
        raise ValueError("自动扫描只接受带原消息时间的明确完成或取消反馈")
    observed = parse_time(p.get("observed_at") or stamp.isoformat())
    if observed > stamp + dt.timedelta(minutes=5):
        raise ValueError("反馈时间不能在未来")
    p["observed_at"] = observed.isoformat(timespec="seconds")
    for key in ("notify_at", "not_before", "deadline"):
        if p.get(key) is not None:
            if p["action"] not in ("postpone", "reopen"):
                raise ValueError("只有改期或重新跟进可以设置日期")
            value = parse_time(p[key])
            if key in ("notify_at", "not_before") and value <= stamp:
                raise ValueError(f"{key} 必须在当前时间之后")
            p[key] = value.isoformat(timespec="seconds")
    if p.get("notify_at") and p.get("deadline") and parse_time(p["notify_at"]) >= parse_time(p["deadline"]):
        raise ValueError("提醒必须早于实际截止时间")
    canonical = json.dumps({k: v for k, v in p.items() if k != "request_key"}, ensure_ascii=False, sort_keys=True)
    key = p.get("request_key") or hashlib.sha256((origin + canonical).encode()).hexdigest()
    if not isinstance(key, str) or not 1 <= len(key) <= 200:
        raise ValueError("request_key 长度应为 1–200")
    p["request_key"] = key
    return p


def record_progress(store, payload, apply=False, origin="skill", stamp=None):
    """Commit the user's fact and a durable sync outbox in one transaction."""
    stamp = stamp or dt.datetime.now(TZ)
    p = normalize(payload, origin, stamp)
    encoded = json.dumps(p, ensure_ascii=False, sort_keys=True)
    with store.connect() as db:
        if apply:
            db.execute("BEGIN IMMEDIATE")
        item = db.execute("SELECT * FROM items WHERE item_id=?", (p["item_id"],)).fetchone()
        if not item:
            raise ValueError("未匹配到现有事项；请先列取台账，不自动创建新事项")
        previous = db.execute("SELECT * FROM progress_events WHERE request_key=?", (p["request_key"],)).fetchone()
        if previous:
            if previous["payload"] != encoded:
                raise ValueError("同一 request_key 不能用于不同反馈")
            return {"recorded": True, "duplicate": True, "event_id": previous["id"], "item_id": p["item_id"], "status": item["status"]}
        if item["progress_at"] and parse_time(p["observed_at"]) < parse_time(item["progress_at"]):
            return {"recorded": False, "ignored": True, "reason": "已有更新的用户反馈", "item_id": p["item_id"], "status": item["status"]}
        closed = item["status"] in ("completed", "cancelled", "dismissed")
        if origin == "scan" and (closed or (item["progress_at"] and parse_time(p["observed_at"]) <= parse_time(item["progress_at"]))):
            return {"recorded": False, "ignored": True, "reason": "已确认状态优先，扫描未覆盖", "item_id": p["item_id"], "status": item["status"]}
        if closed and p["action"] in ("progress", "postpone"):
            raise ValueError("事项已完成或取消；需要明确重新跟进后才能恢复")
        new_status = {"complete": "completed", "cancel": "cancelled", "postpone": "deferred", "reopen": "open"}.get(p["action"], item["status"])
        rows = [dict(r) for r in db.execute("SELECT * FROM reminders WHERE item_id=? ORDER BY notify_at DESC", (p["item_id"],))]
        future = [r for r in rows if r["status"] in ACTIVE_REMINDERS and
                  (parse_time(r["notify_at"]) >= stamp or r["status"] in ("creating", "uncertain"))]
        result = {"recorded": apply, "preview": not apply, "item_id": p["item_id"], "title": item["title"],
                  "old_status": item["status"], "status": new_status, "future_reminders": len(future),
                  "notify_at": p.get("notify_at"), "not_before": p.get("not_before") or p.get("notify_at")}
        if not apply:
            return result
        event_id, created = str(uuid.uuid4()), now()
        result["event_id"] = event_id
        db.execute("INSERT INTO progress_events VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                   (event_id, p["request_key"], p["item_id"], p["action"], item["status"], new_status,
                    p["evidence"], p["source"], origin, p["observed_at"], created, encoded))
        # Explicitly list columns: old installations are migrated additively.
        changes = {"status": new_status, "progress_at": p["observed_at"], "progress_origin": origin,
                   "progress_note": p["evidence"], "last_progress_event": event_id, "updated_at": created}
        if p["action"] in ("postpone", "reopen"):
            changes["not_before"] = p.get("not_before") or p.get("notify_at")
            if "notify_at" in p:
                changes["notify_at"] = p["notify_at"]
            elif p["action"] == "reopen":
                changes["notify_at"] = None
            if "deadline" in p:
                changes["deadline"] = p["deadline"]
        elif p["action"] in ("complete", "cancel"):
            changes["not_before"] = None
        db.execute("UPDATE items SET " + ",".join(k + "=?" for k in changes) + " WHERE item_id=?", tuple(changes.values()) + (p["item_id"],))
        from reminder_core.repository import cancel_item_tasks, defer_item_tasks
        if p["action"] in ("complete", "cancel"):
            cancel_item_tasks(db, p["item_id"], created)
        elif p["action"] in ("postpone", "reopen"):
            defer_item_tasks(db, p["item_id"], created, changes.get("not_before"), reopen=p["action"] == "reopen")
        if p["action"] == "progress":
            return result
        db.execute("UPDATE reminder_jobs SET status='superseded',updated_at=? WHERE item_id=? AND status IN ('pending','blocked')", (created, p["item_id"]))
        chosen = None
        if p.get("notify_at"):
            reusable = [r for r in rows if r["resource_id"] and r["status"] not in ("failed",)]
            chosen = (future or reusable or [None])[0]
            if chosen is None:
                rid = str(uuid.uuid4())
                description = "用户进展：" + p["evidence"] + "\n来源：" + p["source"] + "\nitem_id：" + p["item_id"]
                db.execute("INSERT INTO reminders(id,item_id,idempotency_key,title,description,notify_at,created_at,updated_at,status) VALUES(?,?,?,?,?,?,?,?,'creating')",
                           (rid, p["item_id"], str(uuid.uuid5(uuid.NAMESPACE_URL, event_id)), item["title"], description, p["notify_at"], created, created))
                chosen = {"id": rid, "resource_id": None}
        jobs = [(r, "mute", None) for r in future if not chosen or r["id"] != chosen["id"]]
        if chosen:
            jobs.append((chosen, "reschedule" if chosen["resource_id"] else "schedule", p["notify_at"]))
        for row, operation, target in jobs:
            db.execute("INSERT INTO reminder_jobs(id,event_id,item_id,reminder_id,operation,target_at,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                       (str(uuid.uuid4()), event_id, p["item_id"], row["id"], operation, target, created, created))
        result["queued_sync"] = len(jobs)
    return result


def sync_pending(store, sync_fn=sync_reminder, stamp=None, limit=20, force=False):
    """Caller holds execution_lock. Repeat mutations are read-before-write safe."""
    stamp = stamp or dt.datetime.now(TZ)
    with store.connect() as db:
        query = "SELECT * FROM reminder_jobs WHERE status='pending'"
        args = []
        if not force:
            query += " AND (retry_at IS NULL OR retry_at<=?)"
            args.append(stamp.isoformat(timespec="seconds"))
        query += " ORDER BY created_at LIMIT ?"
        args.append(limit)
        jobs = [dict(r) for r in db.execute(query, args)]
    result = {"synced": [], "errors": []}
    for job in jobs:
        with store.connect() as db:
            current = db.execute("SELECT status FROM reminder_jobs WHERE id=?", (job["id"],)).fetchone()
            row = db.execute("SELECT * FROM reminders WHERE id=?", (job["reminder_id"],)).fetchone()
            if not current or current["status"] != "pending":
                continue
            row = dict(row)
        try:
            response = sync_fn(row, job["operation"], job["target_at"]) or {}
            with store.connect() as db:
                fields = {"updated_at": now(), "error": "", "status": "suppressed" if job["operation"] == "mute" else "scheduled"}
                if job["target_at"]:
                    fields["notify_at"] = job["target_at"]
                if response.get("resource_id"):
                    fields["resource_id"] = response["resource_id"]
                if response.get("url"):
                    fields["url"] = response["url"]
                db.execute("UPDATE reminders SET " + ",".join(k + "=?" for k in fields) + " WHERE id=?", tuple(fields.values()) + (row["id"],))
                db.execute("UPDATE reminder_jobs SET status='done',attempts=attempts+1,last_error='',updated_at=? WHERE id=?", (now(), job["id"]))
            result["synced"].append({"job_id": job["id"], "item_id": job["item_id"], "operation": job["operation"]})
        except Exception as exc:
            blocked = isinstance(exc, SyncError) and exc.blocked
            retry = (stamp + dt.timedelta(minutes=10)).isoformat(timespec="seconds")
            with store.connect() as db:
                db.execute("UPDATE reminder_jobs SET status=?,attempts=attempts+1,retry_at=?,last_error=?,updated_at=? WHERE id=?",
                           ("blocked" if blocked else "pending", retry, str(exc), now(), job["id"]))
            result["errors"].append({"job_id": job["id"], "item_id": job["item_id"], "blocked": blocked, "error": str(exc)})
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    listing = sub.add_parser("list")
    listing.add_argument("--query", default="")
    update = sub.add_parser("update")
    update.add_argument("--input", required=True, help="JSON 文件或 -（stdin）")
    update.add_argument("--apply", action="store_true")
    update.add_argument("--origin", choices=["skill", "manual", "web"], default="skill")
    retry = sub.add_parser("retry")
    retry.add_argument("--force", action="store_true", help="忽略十分钟退避；仍不绕过需人工核对的操作")
    args = parser.parse_args()
    store = Store()
    try:
        if args.command == "list":
            q = args.query.casefold()
            items = [r for r in store.list_rows("items", 2000) if q in (r["title"] + " " + r["item_id"] + " " + r["source"]).casefold()]
            output = {"items": items, "pending_sync": store.list_rows("reminder_jobs", 100)}
            code = 0
        elif args.command == "update":
            raw = sys.stdin.read() if args.input == "-" else Path(args.input).read_text(encoding="utf-8-sig")
            payload = json.loads(raw)
            with execution_lock():
                output = record_progress(store, payload, args.apply, args.origin)
                if args.apply and output.get("recorded"):
                    output["sync"] = sync_pending(store)
            code = 1 if output.get("sync", {}).get("errors") else 0
        else:
            with execution_lock():
                output = sync_pending(store, force=args.force)
            code = 1 if output["errors"] else 0
        print(json.dumps({"ok": code == 0, **output}, ensure_ascii=False))
        return code
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
