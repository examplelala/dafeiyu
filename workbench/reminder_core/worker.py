"""Consume ready tasks. Scheduling and notification delivery are separate collaborators."""
from core.infrastructure.runtime_repository import runtime
from .contracts import ExecutionResult
from .executors import ExecutorRegistry
from .execution.events import Recorder
from core.application.scenes import WorkFlow, QueryFlow
from .execution.backends import registry, RuntimeDispatcher


class Worker:
    def __init__(self, repository, service, executors=None, clock=None, progress=None):
        self.repository = repository
        self.service = service
        self.progress = progress
        self.executors = executors or ExecutorRegistry(store=repository.store)
        self.backends = registry(self.executors)
        self.runtime = runtime(repository.store, lambda: self.clock().isoformat(timespec='seconds'))
        self.flow = WorkFlow(QueryFlow(RuntimeDispatcher(self.runtime, self.backends)))
        self.clock = clock or service.clock

    def run_ready(self, limit=5, task_id=None):
        outcomes = []
        for _ in range(limit):
            task = self.repository.claim(self.clock(), task_id)
            if task is None:
                break
            params = dict(task["params"])
            run_key = 'work:' + task['run_id']
            mirror = None
            if self.progress is not None:
                try:
                    mirror = self.progress(run_key, task)
                except Exception:
                    mirror = None
            trace = Recorder(self.repository.store, run_key,
                             clock=lambda: self.clock().isoformat(timespec='seconds'),
                             on_event=mirror.record if mirror else None)
            trace.emit('准备执行上下文', 'running', step_id='prepare')
            phase = 'prepare'
            try:
                params, precomputed = self.service.prepare(task)
                trace.emit('准备执行上下文', step_id='prepare')
                params['_trace'] = trace.emit
                params['_run_key'] = 'work:' + task['run_id']
                phase = 'precheck' if precomputed else 'execute'
                trace.emit('执行前检查' if precomputed else '执行任务', 'running', {'action': task['action']}, step_id=phase)
                result = precomputed or self.flow.run(task['action'], params, ExecutionResult)
            except Exception as exc:
                result = ExecutionResult(False, error=str(exc), retryable=True)
            trace.emit({'execute': '执行任务', 'prepare': '准备执行上下文', 'precheck': '执行前检查'}[phase],
                       'completed' if result.ok else 'failed', {'error': result.error}, step_id=phase)
            try:
                outcome = self.service.finish(task, params, result)
            except Exception as exc:
                trace.emit('保存结果', 'failed', {'error': str(exc)}, step_id='commit-error')
                outcome = self.repository.finish(task, ExecutionResult(False, error=str(exc)), "failed", stamp=self.clock())
            trace.emit('保存结果', outcome['status'], {'error': result.error}, step_id='commit')
            if mirror is not None:
                try:
                    mirror.finish(outcome['status'])
                except Exception:
                    pass
            outcomes.append({"task_id": task["id"], **outcome})
        return outcomes
