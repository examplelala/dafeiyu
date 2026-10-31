"""Scene ordering, not IO implementations or domain-table mutations."""
from .feedback import FeedbackFlow
from ..contracts import RunRequest


class ReminderFlow:
    def prepare(self, params, result_type):
        return result_type(True, {'text': params['text']})


class QueryFlow:
    def __init__(self, executors):
        self.executors = executors

    def run(self, action, params):
        return self.executors.execute(action, params)


class ProactiveFlow:
    def __init__(self, communications):
        self.communications = communications

    def run(self, intent):
        if intent.kind != 'proactive':
            raise ValueError('主动对话需要 proactive 发言意图')
        return self.communications.publish(intent)


class WorkFlow:
    def __init__(self, query_flow, reminder_flow=None):
        self.query = query_flow
        self.reminder = reminder_flow or ReminderFlow()

    def run(self, action, params, result_type):
        if action == 'notify':
            return self.reminder.prepare(params, result_type)
        return self.query.run(action, params)


class AgentFlow:
    def __init__(self, manager, runtime, backends, launch=lambda a,i: None, can_execute=lambda: True):
        self.manager, self.runtime, self.backends = manager, runtime, backends
        self.launch, self.can_execute = launch, can_execute

    def create(self, body, context=None):
        return self.manager.create(body, invocation=context)

    def start(self, task_id, rounds=None):
        if not self.can_execute():
            raise ValueError('请从 Windows 工作台启动，以使用本机 Claude 模型网关')
        task = self.manager.start(task_id, rounds)
        self.launch(self.manager, task_id)
        return task

    def stop(self, task_id):
        return self.manager.stop(task_id)

    def execute_turn(self, task, turn_id):
        return self.runtime.execute(RunRequest('auto:' + turn_id, 'claude-code', {'task':task,'turn_id':turn_id},
            budget_usd=task['budget_usd']), self.backends)


class ScheduleFlow:
    def __init__(self, scheduler):
        self.scheduler = scheduler

    def run(self):
        return self.scheduler.tick()
