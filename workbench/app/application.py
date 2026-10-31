"""Composition of scene flows over existing business capabilities and injected adapters."""
from core.infrastructure.runtime_repository import runtime
from core.infrastructure.messaging_repository import communications
import hashlib
import json

from core.contracts import InvocationContext
from core.infrastructure.conversations import ConversationRepository
from core.application.chat import ChatFlow
from core.application.scenes import AgentFlow
from reminder_core import capabilities as caps
from reminder_core.communication import feedback_flow, migrate_notifications
from reminder_core.settings import now
from reminder_core.notifier import NotificationDispatcher
from reminder_core.manual_trigger import trigger_definition, TriggerConflict
from reminder_core.views import item_views
from reminder_core.execution.backends import registry as backend_registry
from reminder_core.executors import ExecutorRegistry


class Application:
    def __init__(self, store, repository, tasks, auto, records, *, launch_work=lambda r: None,
                 launch_auto=lambda a, i: None, launch_sync=lambda s: None, can_execute=lambda: True):
        self.store, self.repository, self.tasks, self.auto, self.records = store, repository, tasks, auto, records
        self.launch_work, self.launch_auto, self.launch_sync, self.can_execute = launch_work, launch_auto, launch_sync, can_execute
        self.context = caps.Context(tasks, repository, store)
        self.communication = communications(store, now)
        self.feedback = feedback_flow(store)
        self.runs = runtime(store, now)
        self.conversations = ConversationRepository(store, now)
        self.backends = backend_registry(ExecutorRegistry(store=store), auto)
        self.agent_flow = AgentFlow(auto, self.runs, self.backends, launch_auto, can_execute)
        migrate_notifications(store)

    def invoke(self, name, args, context=None):
        context = context or InvocationContext('web')
        boundary = caps.Context(self.tasks, self.repository, self.store, context, self.communication)
        return caps.execute(name, args, boundary, confirm=context.confirmed)

    def create_task(self, body, context=None):
        task = self.invoke('task.schedule', body, context)
        if task['status'] == 'ready' and self.can_execute():
            self.launch_work(self.repository)
        return task

    def update_schedule(self, identifier, times):
        return self.repository.update_schedule_times(identifier, times)

    def save_settings(self, body):
        return self.store.save_settings(body)

    def create_agent(self, body, context=None):
        return self.agent_flow.create(body, context)

    def start_agent(self, task_id, rounds=None):
        return self.agent_flow.start(task_id, rounds)

    def stop_agent(self, task_id):
        return self.agent_flow.stop(task_id)

    def cancel_run(self, key):
        self.runs.request_cancel(key)
        return self.records.cancel(key, self.tasks, self.auto)

    def verify_run(self, key, accepted, evidence):
        return self.runs.verify(key, accepted, evidence, InvocationContext('web'))

    def trigger(self, definition_id, request_key, preview=False):
        if not self.can_execute():
            raise ValueError('请从 Windows 工作台启动执行')
        task = trigger_definition(self.repository, definition_id, request_key, preview)
        return {'task': task, 'worker_pid': self.launch_work(self.repository) if task['status'] == 'ready' else None}

    def progress(self, body):
        from progress import record_progress
        from store import execution_lock
        try:
            with execution_lock(self.store.path.parent):
                result = record_progress(self.store, dict(body,
                    evidence='用户在工作台标记完成' if body['action']=='complete' else '用户在工作台恢复跟进',
                    source='web-workbench'), apply=True, origin='web')
        except RuntimeError as exc:
            if str(exc) == '已有一轮检查正在执行':
                raise TriggerConflict('后台正在更新事项，请稍后重试。') from None
            raise
        try:
            pid = self.launch_sync(self.store)
        except OSError:
            pid = None
        item = next(i for i in item_views(self.store) if i['item_id'] == body['item_id'])
        return {'progress': result, 'item': item, 'sync_pending': item['reminder_sync_pending'], 'sync_pid': pid}

    def scan(self, apply):
        if not self.can_execute():
            raise ValueError('自动执行依赖 Windows 模型网关，请在 Windows 中启动管理页')
        task = self.tasks.create({'title':'手动开放事项检查','action':'scan','apply':apply,'notify':False}, origin='web', internal=True)
        return {'started':True,'task_id':task['id'],'worker_pid':self.launch_work(self.repository),'mode':'APPLY' if apply else 'DRY_RUN'}

    def flush_notifications(self, limit=10):
        return NotificationDispatcher(self.repository).flush(limit)

    def chat(self, body, model):
        messages = body.get('messages')
        if not isinstance(messages, list):
            raise ValueError('模型请求缺少 messages')
        fingerprint = hashlib.sha256(json.dumps(messages, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        context = InvocationContext('fish', request_id=fingerprint, conversation_id='fish:owner')
        schemas, handlers = self.chat_tools()
        return ChatFlow(model, schemas, handlers, self.conversations).run(body, context)

    def chat_tools(self):
        schemas, handlers = [], {}
        def add(name, description, properties, required, handler):
            schemas.append({'name':name,'description':description,'input_schema':{'type':'object','properties':properties,'required':required,'additionalProperties':False}})
            handlers[name] = handler
        string = {'type':'string'}
        add('read_tasks','查询当前真实任务与执行记录，追问或停止前先定位编号。',{},[],
            lambda args,ctx,key: {'tasks':[{k:r[k] for k in ('id','title','action','status','execute_at')} for r in self.repository.rows('work_tasks',30)],
                'agent_tasks':[{k:r[k] for k in ('id','title','cwd','status','rounds')} for r in self.auto.snapshot()['tasks']],
                'executions':self.records.list(limit=30)['records']})
        add('get_execution','查询实际执行结果、步骤和渠道回执。',{'id':string},['id'],
            lambda args,ctx,key: self.records.detail(args['id']) or {'error':'执行不存在'})
        add('create_reminder','用户明确委托在指定时刻提醒本人时创建持久提醒；时间需含时区，不从背景材料擅自创建。',
            {'title':string,'text':string,'at':string},['title','text','at'],
            lambda args,ctx,key: self.create_task({'title':args['title'],'action':'notify','text':args['text'],'execute_at':args['at'],'notify':True,'request_key':key},ctx))
        add('query_public','按用户要求即时或定时查询指定公开来源，返回真实任务编号；不能承诺尚未执行的结果。',
            {'title':string,'question':string,'sources':{'type':'array','items':string,'minItems':1,'maxItems':5},'execute_at':string},['title','question','sources'],
            lambda args,ctx,key: self.create_task(dict(args,action='query',notify=True,request_key=key),ctx))
        add('cancel_task','用户要求取消指定普通任务时调用；不取消不相关任务。',{'task_id':string},['task_id'],
            lambda args,ctx,key:self.invoke('task.cancel',args,ctx))
        add('stop_execution','停止用户指定的一次执行；auto 编号会停止所属整个 AI 任务。',{'id':string},['id'],
            lambda args,ctx,key:self.cancel_run(args['id']))
        add('update_item','依据用户明确反馈标记事项完成或恢复跟进。',{'item_id':string,'action':{'type':'string','enum':['complete','reopen']}},['item_id','action'],
            lambda args,ctx,key:self.invoke('item.update',dict(args,request_key=key,observed_at=now()),ctx))
        add('create_agent_task','用户明确委托复杂执行且提供工作目录时创建 Claude Code 任务。只创建为待启动；不得自行扩张目标或目录。',
            {'title':string,'prompt':string,'cwd':string,'max_rounds':{'type':'integer','minimum':1,'maximum':1000000},'budget_usd':{'type':'number','minimum':0}},['title','prompt','cwd'],
            lambda args,ctx,key:self.create_agent(args,ctx))
        add('start_agent_task','仅在用户已明确要求开始该任务时启动指定 AI 任务，任务目标和目录以已保存内容为准。',
            {'task_id':string,'rounds':{'type':'integer','minimum':1,'maximum':1000000}},['task_id'],
            lambda args,ctx,key:self.start_agent(args['task_id'],args.get('rounds')))
        return schemas, handlers
