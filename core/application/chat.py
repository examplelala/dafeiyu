"""Bounded chat/tool flow. Tool definitions and implementations come from composition."""
import json
import time
from contextvars import ContextVar

_TOOL_DEADLINE = ContextVar('fish_tool_deadline', default=None)


def remaining_tool_seconds():
    deadline = _TOOL_DEADLINE.get()
    return max(0, deadline - time.monotonic()) if deadline is not None else None


CREATING_TOOLS = ('query_public', 'create_reminder', 'create_agent_task', 'start_agent_task')


def created_action(name, output):
    """Describe a durable task/agent the model just created, for the reply card."""
    if not isinstance(output, dict) or output.get('error'):
        return None
    target = output.get('task') if isinstance(output.get('task'), dict) else output
    identifier = target.get('id') or target.get('task_id') or output.get('task_id')
    if not isinstance(identifier, str) or not identifier:
        return None
    if name in ('create_agent_task', 'start_agent_task'):
        return {'tool': name, 'id': identifier, 'title': str(target.get('title') or 'AI 任务'),
                'card_type': 'task', 'action': 'agent'}
    action = target.get('action')
    return {'tool': name, 'id': identifier, 'title': str(target.get('title') or '任务'),
            'card_type': 'query' if action == 'query' else 'reminder' if action == 'notify' else '',
            'action': action}


class ChatFlow:
    def __init__(self, model, tools, actions, conversations, deadline_seconds=90, max_steps=8,
                 max_calls=8, max_write_calls=4, read_only_tools=(), progress_factory=None):
        self.model, self.tools, self.actions = model, tools, actions
        self.conversations, self.deadline_seconds, self.max_steps = conversations, deadline_seconds, max_steps
        self.max_calls, self.max_write_calls = max_calls, max_write_calls
        self.read_only_tools = frozenset(read_only_tools)
        self.progress_factory = progress_factory

    def run(self, body, context):
        deadline_token = _TOOL_DEADLINE.set(time.monotonic() + self.deadline_seconds)
        observer, attempted = None, False
        latest = next((m.get('content', '') for m in reversed(body['messages']) if m.get('role') == 'user'), '')
        def notify(name, status, data=None, step_id=None):
            nonlocal observer, attempted
            try:
                if not attempted:
                    attempted = True
                    if self.progress_factory:
                        observer = self.progress_factory(context, latest)
                if observer:
                    observer.record(name, status, data, step_id=step_id)
            except Exception:
                pass  # Progress delivery never changes a business operation.
        state = 'failed'
        try:
            result = self._run(body, context, notify)
            state = result.pop('_progress_state', 'completed')
            return result
        except Exception:
            if observer:
                notify('生成回复', 'failed', {'error': '本轮未能完成回复'})
            raise
        finally:
            if observer:
                try:
                    observer.finish(state)
                except Exception:
                    pass
            _TOOL_DEADLINE.reset(deadline_token)

    def _run(self, body, context, notify):
        messages = list(body['messages'])
        latest = next((m.get('content', '') for m in reversed(messages) if m.get('role') == 'user'), '')
        self.conversations.record(context, 'user', latest if isinstance(latest, str) else json.dumps(latest, ensure_ascii=False))
        refs, failures, started, counts, seen, created = [], [], time.monotonic(), {}, {}, []
        errors, successes, exhibits = 0, 0, []
        def with_exhibits(text):
            for item in exhibits:
                if item['id'] not in text:
                    text += '\n\n' + item['markdown']
                update = item.get('location_update')
                if isinstance(update, dict) and update.get('url') and update.get('markdown') and update['url'] not in text:
                    text += '\n\n' + update['markdown']
            return text
        for _ in range(self.max_steps):
            if time.monotonic() - started > self.deadline_seconds:
                break
            result = self.model(dict(body, messages=messages,
                _remaining_seconds=max(1, self.deadline_seconds - (time.monotonic() - started))), self.tools)
            calls = [b for b in result.get('content', []) if b.get('type') == 'tool_use']
            if not calls:
                text = '\n'.join(b.get('text', '') for b in result.get('content', []) if b.get('type') == 'text')
                notes = []
                # A partial failure is a footnote when the turn still produced a
                # durable action. With no successful action at all, the failure
                # must replace the model's claim: the operation did not happen.
                # Read-only lookups never get here: their misses stay in the
                # tool result, and receipts live in the execution card.
                if failures and (created or refs):
                    notes.append('需要留意：\n' + '\n'.join(failures))
                elif failures:
                    text = '本轮有操作未成功或尚待核对：\n' + '\n'.join(failures)
                    result = dict(result, content=[{'type': 'text', 'text': text}])
                if notes:
                    text = (text.strip() + '\n\n' if text.strip() else '') + '\n\n'.join(notes)
                    result = dict(result, content=[{'type': 'text', 'text': text}])
                display_text = with_exhibits(text)
                if display_text != text:
                    result = dict(result, content=[{'type': 'text', 'text': display_text}])
                text = display_text
                result = dict(result, created=created,
                              _progress_state='partial' if errors and successes else 'failed' if errors else 'completed')
                self.conversations.record(context, 'assistant', text, {'actions': refs})
                return result
            messages.append({'role': 'assistant', 'content': result['content']})
            replies, writes = [], 0
            for index, call in enumerate(calls):
                name, args = call.get('name'), call.get('input')
                if index >= self.max_calls:
                    replies.append({'type': 'tool_result', 'tool_use_id': call.get('id', ''),
                                    'content': '本轮工具调用过多，未执行此操作', 'is_error': True})
                    continue
                if name in self.actions and name not in self.read_only_tools and writes >= self.max_write_calls:
                    replies.append({'type': 'tool_result', 'tool_use_id': call.get('id', ''),
                                    'content': '本轮写操作已达上限（%d 个），此操作未执行' % self.max_write_calls,
                                    'is_error': True})
                    continue
                try:
                    if name not in self.actions or not isinstance(args, dict):
                        raise ValueError('不支持的业务工具或参数')
                    if name not in self.read_only_tools:
                        writes += 1
                    if time.monotonic() - started > self.deadline_seconds:
                        raise ValueError('本轮时间已耗尽，此操作未执行')
                    notify(name, 'running', {'input': args}, step_id=call.get('id'))
                    if remaining_tool_seconds() <= 0:
                        raise ValueError('本轮时间已耗尽，此操作未执行')
                    fingerprint = (name, json.dumps(args, sort_keys=True, ensure_ascii=False))
                    if fingerprint not in seen:
                        seen[fingerprint] = counts.get(name, 0)
                        counts[name] = seen[fingerprint] + 1
                    key, cached = self.conversations.claim_action(context, name, args, seen[fingerprint])
                    if cached is None:
                        try:
                            output = self.actions[name](args, context, key)
                            self.conversations.finish_action(key, output)
                        except Exception as exc:
                            self.conversations.finish_action(key, {'error': str(exc)}, str(exc))
                            raise
                    else:
                        output = cached
                    if not isinstance(output, dict):
                        raise ValueError('工具未返回有效结果')
                    if output.get('error'):
                        errors += 1
                    else:
                        successes += 1
                    if name in ('amap_search_map', 'amap_route_map', 'create_map_view', 'create_html_view') and not output.get('error'):
                        exhibit = output.get('artifact')
                        if isinstance(exhibit, dict) and exhibit.get('id') and exhibit.get('markdown') and exhibit not in exhibits:
                            exhibits.append(exhibit)
                    notify(name, 'failed' if output.get('error') else 'completed',
                           {'output': output}, step_id=call.get('id'))
                    if output.get('error') and name not in self.read_only_tools:
                        failures.append(str(name) + '：' + str(output['error']))
                    if name in CREATING_TOOLS:
                        record = created_action(name, output)
                        if record and record not in created:
                            created.append(record)
                    if name not in self.read_only_tools and (output.get('id') or output.get('task_id')):
                        receipt = name + '：' + str(output.get('id') or output.get('task_id')) + '（' + str(output.get('status') or '已保存') + '）'
                        if receipt not in refs:
                            refs.append(receipt)
                    replies.append({'type': 'tool_result', 'tool_use_id': call['id'], 'content': json.dumps(output, ensure_ascii=False), 'is_error': bool(output.get('error'))})
                except Exception as exc:
                    errors += 1
                    notify(name or '未知工具', 'failed', {'error': str(exc)}, step_id=call.get('id'))
                    if name not in self.read_only_tools:
                        failures.append(str(name) + '：' + str(exc))
                    replies.append({'type': 'tool_result', 'tool_use_id': call.get('id', ''), 'content': str(exc), 'is_error': True})
            messages.append({'role': 'user', 'content': replies})
        text = '本轮已达到工具调用或时间上限，已停止本轮处理。'
        if created:
            text += '已创建的任务已保存，请查看对应任务状态。'
        else:
            text += '尚未完成的内容需要重新发起。'
        text = with_exhibits(text)
        self.conversations.record(context, 'assistant', text, {'actions': refs})
        return {'type': 'message', 'role': 'assistant', 'content': [{'type': 'text', 'text': text}],
                'stop_reason': 'end_turn', 'created': created, '_progress_state': 'partial'}
