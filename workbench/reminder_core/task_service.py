"""Application decisions: lifecycle, retries, scan application and feedback handoff."""
import datetime as dt
import hashlib
import json
import logging

from .contracts import ExecutionResult, task_request
from .communication import feedback_flow
from .settings import TZ, now, parse_time, validate_settings
from core.execution import RetryPolicy


def retry_delay(task, result):
    """How long to wait before retrying, or None when this attempt is final.

    Scans get one delayed retry even when the executor reports a non-retryable
    failure: a gateway that was not up at 03:00 is exactly the case we must not
    lose a whole day over.
    """
    return RetryPolicy.delay(task['action'], task['attempts'], task['max_attempts'], result)


class TaskService:
    def __init__(self, repository, clock=None):
        self.repository = repository
        self.store = repository.store
        self.clock = clock or (lambda: dt.datetime.now(TZ))

    def create(self, data, origin="manual", internal=False, invocation=None):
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
        return self.repository.insert(spec, fingerprint, origin, invocation)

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
        if task['action'] == 'mcd' and params.get('mcd', {}).get('location_mode') == 'mobile':
            from core.location import LocationRepository
            location = LocationRepository(self.store, self.clock).status()
            if not location['usable']:
                return params, ExecutionResult(True, {'status': 'skipped', 'hit': False,
                    'summary': location['reason'], 'location': location})
            fix = location['fix']
            params['mcd'] = params['mcd'] | {k: fix[k] for k in ('latitude', 'longitude')}
            params['_location'] = {k: fix[k] for k in ('observed_at', 'accuracy_m', 'source')}
        if task["action"] == "scan":
            apply = params.get("apply", True)
            params["feedback_sync"] = {"synced": [], "errors": []}
            if apply:
                from progress import sync_pending
                from store import execution_lock
                with execution_lock():
                    self.store.release_deferrals()
                    params["feedback_sync"] = sync_pending(self.store)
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
        can_apply = apply and execution.payload.get("delivery_checks", {}).get("ok") is True
        with execution_lock():
            result = process_plan(self.store, run_id, execution.payload["plan"], params["config"], can_apply)
            result['evidence_rejections'] = execution.payload.get('evidence_rejections', [])
            result['withheld_actions'] = execution.payload.get('withheld_actions', [])
            result["followups"] = {"created": [], "skipped": []}
            if can_apply:
                from .followups import create, say_request
                result["followups"] = create(self, execution.payload["plan"].get("followups", []),
                                             params["config"], self.clock(),
                                             candidates=execution.payload["plan"].get("candidates", []))
                said = execution.payload["plan"].get("say") or ""
                result["say"] = None
                today = self.clock().astimezone(TZ).date().isoformat()
                with self.store.connect() as db:
                    said_today = db.execute(
                        "SELECT 1 FROM work_tasks WHERE origin='scan' AND title='现在提醒你' "
                        "AND substr(execute_at,1,10)=? AND status!='cancelled'", (today,)).fetchone()
                if said and said_today:
                    # At most one "现在提醒你" a day; later runs stay quiet.
                    result["say"] = {"skipped": "今天已经提醒过一次"}
                elif said:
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
            result["errors"].append("提醒目标核对未完成，本轮仅预览，未创建新提醒")
        partial = any(not v["ok"] for v in execution.sources.values()) or bool(result["errors"])
        self.store.finish_run(run_id, "partial" if partial else "completed", result, execution.sources, cost=execution.cost_usd, raw=execution.raw_output)
        return ExecutionResult(not partial, {"legacy_run_id": run_id, **result}, error="部分来源或提醒操作失败" if partial else "",
                               cost_usd=execution.cost_usd, sources=execution.sources, raw_output=execution.raw_output)

    def finish(self, task, params, result):
        if task["action"] == "scan" and params.get("legacy_run_id"):
            current = self.repository.get(task["id"])
            if (not current or current["status"] != "running" or current["claim_token"] != task["claim_token"]
                    or current["version"] != task["version"]):
                self.store.finish_run(params["legacy_run_id"], "cancelled", {}, result.sources, "任务已取消或执行版本已失效")
                return self.repository.finish(task, result, "cancelled", stamp=self.clock())
            trace = params.get('_trace', lambda *args, **kwargs: None)
            trace('处理扫描结果与业务安排', 'running', step_id='apply')
            try:
                result = self._apply_scan(params, result)
            except Exception as exc:
                trace('处理扫描结果与业务安排', 'failed', {'error': str(exc)}, step_id='apply')
                raise
            trace('处理扫描结果与业务安排', 'completed' if result.ok else 'failed',
                  {'error': result.error, 'legacy_run_id': result.payload.get('legacy_run_id')}, step_id='apply')
        delay = retry_delay(task, result)
        if delay is not None:
            return self.repository.finish(task, result, "retry", retry_at=(self.clock() + delay).isoformat(timespec="seconds"), stamp=self.clock())
        status = "completed" if result.ok else "expired" if result.payload.get("status") == "expired" else "failed"
        outcome = self.repository.finish(task, result, status, stamp=self.clock())
        try:
            feedback_flow(self.store, lambda: self.clock().isoformat(timespec='seconds')).process('work:' + task['run_id'])
        except Exception:
            logging.getLogger(__name__).exception('Feedback remains in the durable event queue')
        with self.store.connect() as db:
            note = db.execute('SELECT id FROM work_notifications WHERE run_id=?', (task['run_id'],)).fetchone()
        outcome['notification_id'] = note[0] if note else None
        return outcome
