"""Consume ready tasks. Scheduling and notification delivery are separate collaborators."""
from .contracts import ExecutionResult
from .executors import ExecutorRegistry


class Worker:
    def __init__(self, repository, service, executors=None, clock=None):
        self.repository = repository
        self.service = service
        self.executors = executors or ExecutorRegistry()
        self.clock = clock or service.clock

    def run_ready(self, limit=5, task_id=None):
        outcomes = []
        for _ in range(limit):
            task = self.repository.claim(self.clock(), task_id)
            if task is None:
                break
            params = dict(task["params"])
            try:
                params, precomputed = self.service.prepare(task)
                result = precomputed or self.executors.execute(task["action"], params)
            except Exception as exc:
                result = ExecutionResult(False, error=str(exc), retryable=True)
            try:
                outcome = self.service.finish(task, params, result)
            except Exception as exc:
                outcome = self.repository.finish(task, ExecutionResult(False, error=str(exc)), "failed", stamp=self.clock())
            outcomes.append({"task_id": task["id"], **outcome})
        return outcomes
