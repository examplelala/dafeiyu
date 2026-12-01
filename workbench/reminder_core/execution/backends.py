"""Concrete backend adapters. Only these adapters know legacy executor/CLI APIs."""
from core.contracts import BackendCapabilities, RunRequest
from core.execution import BackendRegistry


class BusinessBackend:
    def __init__(self, action, executors):
        self.action = action
        self.executors = executors

    def execute(self, params):
        return self.executors.execute(self.action, params)


class RuntimeDispatcher:
    def __init__(self, runtime, registry):
        self.runtime, self.registry = runtime, registry

    def execute(self, action, params):
        return self.runtime.execute(RunRequest(params['_run_key'], action, params), self.registry)


class ClaudeCodeBackend:
    def __init__(self, manager):
        self.manager = manager

    def execute(self, request):
        from ..autocontinue import execute_with_fallback
        return execute_with_fallback(self.manager, request['task'], request['turn_id'], request.get('executor'))


def registry(executors=None, auto=None):
    result = BackendRegistry()
    if executors is not None:
        for action in ('query', 'scan', 'mcd'):
            result.register(BackendCapabilities(action, read_only=action != 'scan',
                recovery='reconcile' if action == 'scan' else 'restart'), BusinessBackend(action, executors))
    if auto is not None:
        result.register(BackendCapabilities('claude-code', streaming=True,
            cancellation='terminate-process', recovery='resume-session'), ClaudeCodeBackend(auto))
    return result
