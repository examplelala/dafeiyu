"""Application decisions: lifecycle, retries, scan application and notification content."""
import datetime as dt
import hashlib
import json

from .contracts import ExecutionResult, task_request
from .fish_link import fish_notification
from .settings import TZ, now, parse_time, validate_settings


def retry_delay(task, result):
    """How long to wait before retrying, or None when this attempt is final.

    Scans get one delayed retry even when the executor reports a non-retryable
    failure: a gateway that was not up at 03:00 is exactly the case we must not
    lose a whole day over.
    """
    if result.ok or task["attempts"] >= task["max_attempts"]:
        return None
    if not (result.retryable or task["action"] == "scan"):
        return None
    return dt.timedelta(minutes=30) if task["action"] == "scan" else dt.timedelta(minutes=1)


class TaskService:
    def __init__(self, repository, clock=None):
        self.repository = repository
        self.store = repository.store
        self.clock = clock or (lambda: dt.datetime.now(TZ))

    def create(self, data, origin="manual", internal=False):
        if not isinstance(data, dict):
            raise ValueError("任务必须是 JSON 对象")
        canonical = {k: v for k, v in data.items() if k != "request_key"}
        fingerprint = hashlib.sha256(json.dumps(canonical, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        if data.get("request_key"):
            previous = self.repository.find_request(data["request_key"])
            if previous:
                if previous["request_hash"] != fingerprint:
                    raise ValueError("同一请求键不能用于不同任务")
                return previous
        spec = task_request(data, self.clock(), internal)
        return self.repository.insert(spec, fingerprint, origin)

    def cancel(self, task_id):
        task = self.repository.cancel(task_id, now())
        if task is None:
            raise ValueError("任务不存在")
        return task

    def prepare(self, task):
        config = self.store.settings() | (task["params"].get("overrides") or {})
        validate_settings(config)
        params = dict(task["params"]) | {"config": config}
        if parse_time(task["expires_at"]) < self.clock():
            return params, ExecutionResult(False, {"status": "expired", "summary": "已错过允许的补跑时间，本次没有执行查询。"}, error="任务已过补跑截止时间")
        if task["action"] == "scan":
            apply = params.get("apply", True)
            params["feedback_sync"] = {"synced": [], "errors": []}
            if apply:
                from progress import sync_pending
                from store import execution_lock
                with execution_lock():
                    self.store.release_deferrals()
                    params["feedback_sync"] = sync_pending(self.store)
            params["stored_context"] = "\n## 持久事项台账\n" + json.dumps(self.store.list_rows("items", 2000), ensure_ascii=False)
            params["stored_context"] += "\n## 已安排提醒\n" + json.dumps(self.store.list_rows("reminders", 2000), ensure_ascii=False)
            params["legacy_run_id"] = self.store.start_run("APPLY" if apply else "DRY_RUN", config, "task:" + task["id"])
            self.repository.run_context(task["run_id"], {"legacy_run_id": params["legacy_run_id"]})
            if not config["enabled"]:
                return params, ExecutionResult(True, {"paused": True})
        return params, None

    def _apply_scan(self, params, execution):
        from .reminder_service import process_plan
        from progress import sync_pending
        from store import execution_lock
        run_id = params["legacy_run_id"]
        feedback = params["feedback_sync"]
        if not execution.ok:
            result = {"feedback_sync": feedback}
            self.store.finish_run(run_id, "failed", result, execution.sources, execution.error, execution.cost_usd, execution.raw_output)
            return ExecutionResult(False, {**execution.payload, "legacy_run_id": run_id}, error=execution.error,
                                   retryable=execution.retryable, cost_usd=execution.cost_usd,
                                   sources=execution.sources, raw_output=execution.raw_output)
        if execution.payload.get("paused"):
            self.store.finish_run(run_id, "paused", {"feedback_sync": feedback}, {})
            return ExecutionResult(True, {"paused": True, "legacy_run_id": run_id})
        apply = params.get("apply", True)
        can_apply = apply and all(execution.sources.get(k, {}).get("ok") for k in ("tasks", "calendar"))
        with execution_lock():
            if apply:
                self.store.enrich_legacy_titles(execution.payload.get("context", ""))
            result = process_plan(self.store, run_id, execution.payload["plan"], params["config"], can_apply)
            result["followups"] = {"created": [], "skipped": []}
            if can_apply:
                from .followups import create, say_request
                result["followups"] = create(self, execution.payload["plan"].get("followups", []),
                                             params["config"], self.clock())
                said = execution.payload["plan"].get("say") or ""
                result["say"] = None
                if said:
                    try:
                        task = self.create(say_request(run_id, said, self.clock()),
                                           origin="scan", internal=True)
                        result["say"] = {"task_id": task["id"], "status": task["status"]}
                    except Exception as exc:
                        result["errors"].append({"say": str(exc)[:200]})
            if apply:
                later = sync_pending(self.store)
                feedback = {k: feedback[k] + later[k] for k in ("synced", "errors")}
        if execution.payload.get('model_used'):
            result['model_used'] = execution.payload['model_used']
            result['model_attempts'] = execution.payload.get('model_attempts',[])
            with self.store.connect() as db:
                db.execute('UPDATE runs SET model=? WHERE id=?',(execution.payload['model_used'],run_id))
        result["feedback_sync"] = feedback
        result["errors"].extend(feedback["errors"])
        if apply and not can_apply:
            result["errors"].append("任务或日历查询失败，本轮仅预览，未创建新提醒")
        partial = any(not v["ok"] for v in execution.sources.values()) or bool(result["errors"])
        self.store.finish_run(run_id, "partial" if partial else "completed", result, execution.sources, cost=execution.cost_usd, raw=execution.raw_output)
        return ExecutionResult(not partial, {"legacy_run_id": run_id, **result}, error="部分来源或提醒操作失败" if partial else "", cost_usd=execution.cost_usd)

    def finish(self, task, params, result):
        if task["action"] == "scan" and params.get("legacy_run_id"):
            current = self.repository.get(task["id"])
            if (not current or current["status"] != "running" or current["claim_token"] != task["claim_token"]
                    or current["version"] != task["version"]):
                self.store.finish_run(params["legacy_run_id"], "cancelled", {}, result.sources, "任务已取消或执行版本已失效")
                return self.repository.finish(task, result, "cancelled", stamp=self.clock())
            result = self._apply_scan(params, result)
        delay = retry_delay(task, result)
        if delay is not None:
            return self.repository.finish(task, result, "retry", retry_at=(self.clock() + delay).isoformat(timespec="seconds"), stamp=self.clock())
        status = "completed" if result.ok else "expired" if result.payload.get("status") == "expired" else "failed"
        text = None
        if task["notify"]:
            if task["action"] == "notify" and result.ok:
                text = result.payload["text"]
            else:
                labels = {"found": "查到相关信息", "not_found": "所查来源未发现相关信息", "uncertain": "暂不能确认", "failed": "查询未成功", "expired": "错过执行窗口"}
                label = labels.get(result.payload.get("status"), "查询完成" if result.ok else "执行失败")
                text = f"【{task['title']}】\n{label}\n{result.payload.get('summary') or '执行过程未成功完成，详情已保存在管理页。'}"
                text += "\n查询时间：" + (result.payload.get("checked_at") or now())
                sources = result.payload.get("sources") or []
                if sources:
                    text += "\n来源：\n" + "\n".join(s["url"] for s in sources if s.get("url"))
        return self.repository.finish(task, result, status, text=fish_notification(text), stamp=self.clock())
