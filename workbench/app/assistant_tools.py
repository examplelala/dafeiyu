"""Durable, model-independent entry point for Claude Code skills."""
from core.contracts import InvocationContext

TOOLS = frozenset(('read_tasks', 'get_execution', 'create_reminder', 'query_public', 'research_materials',
    'cancel_task', 'stop_execution', 'update_item', 'create_agent_task', 'start_agent_task',
    'manage_schedule', 'delete_task', 'search_conversations', 'read_conversation'))


def schemas(application):
    definitions, _ = application.chat_tools()
    return {'tools': [definition for definition in definitions if definition['name'] in TOOLS]}


def invoke(application, body):
    if not isinstance(body, dict) or set(body) - {'tool', 'arguments', 'request_key', 'user_text', 'confirm'}:
        raise ValueError('工具请求格式不正确')
    name, args = body.get('tool'), body.get('arguments', {})
    key, text = body.get('request_key'), body.get('user_text', '')
    if not isinstance(name, str) or name not in TOOLS or not isinstance(args, dict):
        raise ValueError('不支持的工作台工具')
    if not isinstance(key, str) or not key.strip() or len(key) > 200:
        raise ValueError('需要稳定的 request_key，重试时复用原值')
    if not isinstance(text, str) or len(text) > 16000 or type(body.get('confirm', False)) is not bool:
        raise ValueError('用户原话或确认标记格式不正确')
    if name not in {'read_tasks', 'get_execution', 'search_conversations', 'read_conversation'} and not text.strip():
        raise ValueError('执行操作需要提供用户本轮的明确要求 user_text')
    definitions, handlers = application.chat_tools()
    definition = next(value for value in definitions if value['name'] == name)['input_schema']
    if set(args) - set(definition.get('properties', {})) or any(field not in args for field in definition.get('required', [])):
        raise ValueError('工具参数缺失或包含未知字段，请先查看工具定义')
    context = InvocationContext('skill', request_id=key, conversation_id='assistant:skills',
                                user_text=text, confirmed=body.get('confirm', False))
    application.conversations.record(context, 'user', text)
    action, previous = application.conversations.claim_action(context, name, args)
    if previous is not None:
        return {'result': previous, 'replayed': True}
    try:
        result = handlers[name](args, context, action)
    except Exception as exc:
        application.conversations.finish_action(action, {'error': str(exc)}, error=str(exc))
        raise
    application.conversations.finish_action(action, result)
    return {'result': result}
