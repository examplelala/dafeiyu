"""Bounded chat/tool flow. Tool definitions and implementations come from composition."""
import json
import time


class ChatFlow:
    def __init__(self, model, tools, actions, conversations, deadline_seconds=90, max_steps=4):
        self.model, self.tools, self.actions = model, tools, actions
        self.conversations, self.deadline_seconds, self.max_steps = conversations, deadline_seconds, max_steps

    def run(self, body, context):
        messages = list(body['messages'])
        latest = next((m.get('content', '') for m in reversed(messages) if m.get('role') == 'user'), '')
        self.conversations.record(context, 'user', latest if isinstance(latest, str) else json.dumps(latest, ensure_ascii=False))
        refs, failures, started, counts, seen = [], [], time.monotonic(), {}, {}
        for _ in range(self.max_steps):
            if time.monotonic() - started > self.deadline_seconds:
                break
            result = self.model(dict(body, messages=messages,
                _remaining_seconds=max(1, self.deadline_seconds - (time.monotonic() - started))), self.tools)
            calls = [b for b in result.get('content', []) if b.get('type') == 'tool_use']
            if not calls:
                text = '\n'.join(b.get('text', '') for b in result.get('content', []) if b.get('type') == 'text')
                if failures:
                    text = '本轮有操作未成功或尚待核对：\n' + '\n'.join(failures)
                    result = dict(result, content=[{'type':'text','text':text}])
                # Durable tool receipts are also visible even if the model omits an identifier.
                if refs:
                    text += '\n\n操作记录：\n' + '\n'.join(refs)
                    result = dict(result, content=[{'type': 'text', 'text': text}])
                self.conversations.record(context, 'assistant', text, {'actions': refs})
                return result
            messages.append({'role': 'assistant', 'content': result['content']})
            replies = []
            for call in calls[:6]:
                name, args = call.get('name'), call.get('input')
                try:
                    if name not in self.actions or not isinstance(args, dict):
                        raise ValueError('不支持的业务工具或参数')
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
                    if output.get('error'):
                        failures.append(str(name) + '：' + str(output['error']))
                    if output.get('id') or output.get('task_id'):
                        refs.append(name + '：' + str(output.get('id') or output.get('task_id')) + '（' + str(output.get('status') or '已保存') + '）')
                    replies.append({'type': 'tool_result', 'tool_use_id': call['id'], 'content': json.dumps(output, ensure_ascii=False), 'is_error': bool(output.get('error'))})
                except Exception as exc:
                    failures.append(str(name) + '：' + str(exc))
                    replies.append({'type': 'tool_result', 'tool_use_id': call.get('id', ''), 'content': str(exc), 'is_error': True})
            for call in calls[6:]:
                replies.append({'type':'tool_result','tool_use_id':call.get('id',''),'content':'本轮工具调用过多，未执行此操作','is_error':True})
            messages.append({'role': 'user', 'content': replies})
        text = '本轮已达到工具调用或时间上限。已受理的操作请按记录查询，不重复创建。' + ('\n' + '\n'.join(refs) if refs else '')
        self.conversations.record(context, 'assistant', text, {'actions': refs})
        return {'type': 'message', 'role': 'assistant', 'content': [{'type': 'text', 'text': text}], 'stop_reason': 'end_turn'}
