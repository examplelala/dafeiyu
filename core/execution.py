"""Execution lifecycle. Queue/schedule state belongs to its task owner, never a channel."""
import datetime as dt
from dataclasses import asdict

from .contracts import RunRequest


class BackendRegistry:
    def __init__(self):
        self._entries = {}

    def register(self, capabilities, backend):
        if capabilities.name in self._entries:
            raise ValueError('执行后端重复：' + capabilities.name)
        self._entries[capabilities.name] = capabilities, backend

    def get(self, name):
        if name not in self._entries:
            raise ValueError('执行后端未安装：' + name)
        return self._entries[name][1]

    def describe(self):
        return [asdict(cap) for cap, _ in self._entries.values()]


class RunService:
    """Execution capability. Persistence and backend implementations are injected."""
    def __init__(self, repository, clock):
        self.repository, self.clock = repository, clock

    def get(self, key):
        return self.repository.get(key)

    def request_cancel(self, key):
        return self.repository.request_cancel(key)

    def execute(self, request, registry):
        if not isinstance(request, RunRequest):
            raise ValueError('需要明确的执行请求')
        run = self.get(request.key)
        if not run or run['status'] != 'running':
            raise ValueError('执行已结束或尚未登记')
        if run['cancel_requested_at']:
            raise ValueError('执行已请求取消')
        if request.deadline and dt.datetime.fromisoformat(request.deadline) < dt.datetime.fromisoformat(self.clock()):
            raise ValueError('执行已超过截止时间')
        if request.budget_usd is not None and (type(request.budget_usd) not in (float,int) or request.budget_usd < 0):
            raise ValueError('执行预算无效')
        return registry.get(request.backend).execute(request.params)

    def verify(self, key, accepted, evidence, context):
        run = self.get(key)
        if not run or run['status'] == 'running':
            raise ValueError('只能验收已结束的执行')
        if type(accepted) is not bool or not isinstance(evidence, str) or not 1 <= len(evidence.strip()) <= 4000:
            raise ValueError('请填写 1–4000 字的实际验收依据')
        if accepted and run['status'] != 'completed':
            raise ValueError('执行未成功结束，不能标为验收通过')
        return self.repository.verify(key, accepted, evidence.strip(), context)


class RetryPolicy:
    @staticmethod
    def delay(action, attempts, maximum, result):
        if result.ok or attempts >= maximum or not (result.retryable or action == 'scan'):
            return None
        return dt.timedelta(minutes=30 if action == 'scan' else 1)


class ResultVerifier:
    """Verify the contract; objective acceptance is separate from process/round completion."""
    @staticmethod
    def classify(backend, status, payload):
        if status not in ('completed', 'failed', 'cancelled', 'expired', 'retry', 'interrupted', 'partial'):
            raise ValueError('执行结果状态无效')
        if status != 'completed':
            return 'not_verified'
        return 'round_finished' if backend == 'claude-code' else 'result_recorded'
