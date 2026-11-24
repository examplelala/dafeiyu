"""Compact Feishu cards; free replies use the native chat composer.

CC Connect's rich cards inform the status header and collapsed details layout.
"""
import datetime as dt
import html
import re
from urllib.parse import urlsplit


TYPES = {
    'local_window': ('大小姐', '本地窗口', 'indigo'),
    'direct': ('小鱼', '日常聊天', 'wathet'),
    'proactive': ('碎碎念', '未加入聊天', 'turquoise'),
    'reminder': ('提醒', '独立事项', 'orange'),
    'query': ('查询', '独立问答', 'blue'),
    'task': ('AI 任务', '本任务', 'indigo'),
    'judge': ('评判者', '本任务', 'violet'),
    'feedback': ('通知', '独立问答', 'violet'),
    'error': ('异常', '独立问答', 'red'),
}
ICONS = {'direct': 'chat_outlined', 'proactive': 'chat_outlined',
         'reminder': 'bell_outlined', 'query': 'search_outlined',
         'task': 'robot_outlined', 'judge': 'robot_outlined', 'feedback': 'info_outlined', 'error': 'warning_outlined'}


def markdown(text, **fields):
    body = html.escape(str(text).strip(), quote=False)
    body = re.sub(r'(?m)^#{1,6}\s+(.+)$', r'**\1**', body)
    fields.setdefault('text_size', 'heading')
    return dict(tag='markdown', content=body, **fields)


def panel(title, text):
    return {'tag': 'collapsible_panel', 'expanded': False,
            'header': {'title': {'tag': 'plain_text', 'content': title}},
            'border': {'color': 'grey', 'corner_radius': '8px'},
            'padding': '12px 16px 12px 16px', 'vertical_spacing': '8px', 'elements': [markdown(text)]}


def split_content(text):
    """Keep a short opening paragraph; preserve long blocks intact in the fold."""
    lead, separator, detail = text.strip().partition('\n\n')
    if len(text) > 300:
        if separator and len(lead) <= 240 and '```' not in lead and '~~~' not in lead:
            return lead, detail
        return '', text.strip()
    return text, ''


OUTCOME_LABELS = {
    'found': ('已找到', 'green'),
    'not_found': ('未找到', 'grey'),
    'uncertain': ('待核对', 'orange'),
    'failed': ('未成功', 'red'),
    'expired': ('已过期', 'grey'),
}


def status_label(kind, metadata):
    if kind == 'judge':
        if metadata.get('status') == 'waiting_user':
            if metadata.get('rounds_exhausted'):
                return '轮次用完·等你决策', 'orange'
            return '等你回答', 'orange'
        if metadata.get('status') == 'answer_received':
            return '已收到回答', 'blue'
        if metadata.get('status') == 'goal_completed':
            return '目标已完成', 'green'
        if metadata.get('status') == 'round_limit':
            return '轮次已用完', 'grey'
    outcome = metadata.get('outcome')
    if outcome in OUTCOME_LABELS:
        return OUTCOME_LABELS[outcome]
    status = metadata.get('status', '')
    if status == 'accepted':
        return '已受理', 'blue'
    if status in ('failed', 'partial', 'expired', 'interrupted') or kind == 'error':
        return '需要留意', 'red'
    if kind == 'task':
        return ('本批结束', 'green') if status == 'completed' else ('任务进展', 'blue')
    if kind == 'query' and status == 'completed':
        return '查询结束', 'green'
    return '', 'blue'


def action_url(metadata):
    url = str(metadata.get('url') or '')
    try:
        parsed = urlsplit(url)
    except ValueError:
        return ''
    if parsed.scheme in ('http', 'https') and parsed.hostname and not parsed.username and not parsed.password:
        return url
    return ''


def category(metadata):
    return metadata.get('card_type') or ('task' if str(metadata.get('run_id', '')).startswith('auto:')
                                        else metadata.get('kind', 'feedback'))


def build_card(text, metadata=None):
    metadata = metadata or {}
    kind = category(metadata)
    label, scope, color = TYPES.get(kind, TYPES['feedback'])
    if metadata.get('isolated'):
        scope = '本任务' if kind in ('task', 'judge') else '独立问答'
    title = str(metadata.get('title') or '')
    if metadata.get('urgent') is True:
        title = '紧急 · ' + title
    heading = label + ('｜' + title[:28] if title and title != label else '')
    state, state_color = status_label(kind, metadata)
    if state_color in ('red', 'green', 'orange', 'grey'):
        color = state_color
    lead, detail = split_content(text)
    elements = [markdown(lead, element_id='main_text')] if lead else []
    if lead and len(lead) <= 90 and '\n' not in lead and '`' not in lead:
        elements[0]['text_size'] = 'heading-3'
    if detail:
        elements.append(panel('查看完整内容', detail))
    if kind == 'judge' and metadata.get('judge_question'):
        elements = [markdown(metadata['judge_question'], element_id='main_text')]
        options = metadata.get('judge_options') or []
        if options:
            elements.append(markdown('\n'.join(chr(65+i) + '. ' + str(option) for i, option in enumerate(options[:4]))))
        if metadata.get('judge_recommendation'):
            elements.append(markdown('建议：' + str(metadata['judge_recommendation'])))
        if metadata.get('rounds_exhausted'):
            elements.append(markdown('本批执行轮数已用完。可引用回复这张卡片回答；回答不会自动增加执行轮数。'))
    details = metadata.get('details')
    if isinstance(details, list):
        for item in details[:2]:
            if isinstance(item, dict) and isinstance(item.get('text'), str) and item['text'].strip():
                excerpt = item['text'][:1800]
                if len(item['text']) > 1800:
                    excerpt += '\n\n（节选，完整记录见详情。）'
                elements.append(panel(str(item.get('title') or '执行记录')[:28], excerpt))
    url = action_url(metadata)
    if metadata.get('callback_probe') is True:
        verified = metadata.get('callback_verified') is True
        elements.append({'tag': 'button', 'type': 'default' if verified else 'primary',
            'text': {'tag': 'plain_text', 'content': '回调已验证' if verified else '测试回调'},
            'disabled': verified, 'element_id': 'callback_probe',
            'behaviors': [{'type': 'callback', 'value': {'action': 'fish_test_callback'}}]})
    # The scope is a native pill; only this controlled markup bypasses escaping.
    # Model-written text still goes through markdown() and cannot create tags.
    scope_color = 'wathet' if kind == 'direct' and not metadata.get('isolated') else 'neutral'
    footer = "<text_tag color='" + scope_color + "'>" + scope + '</text_tag>'
    if kind == 'local_window':
        footer += '　来自大小姐 · 本地窗口；回复由小鱼处理'
    footer += '　[查看详情](' + html.escape(url, quote=False) + ')' if url else ''
    elements.append({'tag': 'markdown', 'content': footer, 'text_size': 'normal', 'element_id': 'context_note'})
    header = {'title': {'tag': 'plain_text', 'content': heading}, 'template': color,
              'padding': '14px 20px 14px 20px',
              'icon': {'tag': 'standard_icon', 'token': ICONS.get(kind, 'info_outlined')}}
    if state and (metadata.get('status') or metadata.get('outcome')):
        header['text_tag_list'] = [{'tag': 'text_tag', 'text': {'tag': 'plain_text', 'content': state},
                                    'color': state_color}]
    if metadata.get('preview_index'):
        header.setdefault('text_tag_list', []).append({
            'tag': 'text_tag', 'text': {'tag': 'plain_text',
            'content': '样例 ' + str(metadata['preview_index']) + '/' + str(metadata['preview_total'])},
            'color': 'neutral'})
    return {
        'schema': '2.0',
        'config': {'update_multi': True, 'width_mode': 'default',
                   'summary': {'content': '[' + label + '] ' + re.sub(r'<[^>]*>', '', text.strip())[:100]}},
        'header': header,
        'body': {'direction': 'vertical', 'padding': '18px 20px 18px 20px', 'vertical_spacing': '14px', 'elements': elements},
    }


# --- Execution progress card (mirrors cc-connect's progress_card.go) ---
PROGRESS_STATES = {
    'running': ('进行中', 'blue'),
    'waiting': ('等待审批', 'orange'),
    'completed': ('已完成', 'green'),
    'partial': ('本轮未完整完成', 'orange'),
    'failed': ('失败', 'red'),
}
PROGRESS_PAGE_SIZE = 8
PROGRESS_HISTORY_LIMIT = 200


def _progress_elapsed(started_at, finished_at, now_text):
    try:
        start = dt.datetime.fromisoformat(str(started_at))
        end = dt.datetime.fromisoformat(str(finished_at or now_text))
        return max(0, int((end - start).total_seconds()))
    except (ValueError, TypeError, OverflowError):
        return 0


def _progress_button(label, action, run_key, page=None):
    value = {'action': action, 'run_key': run_key}
    if page is not None:
        value['page'] = page
    return {'tag': 'button', 'type': 'default',
            'text': {'tag': 'plain_text', 'content': label},
            'behaviors': [{'type': 'callback', 'value': value}]}


def _progress_entry(entry):
    title = html.escape(str(entry.get('title') or '更新'), quote=False)
    detail = html.escape(str(entry.get('detail') or ''), quote=False)
    kind = entry.get('kind')
    if kind == 'error':
        body = "<text_tag color='red'>错误</text_tag>\n**" + title + '**'
        if detail:
            body += '\n' + detail
    elif kind == 'tool_use':
        body = "<text_tag color='blue'>工具调用</text_tag> **" + title + '**'
        if detail:
            body += '\n' + detail
    elif kind == 'tool_result':
        dot = {'completed': '🟢', 'failed': '🔴'}.get(entry.get('status'), '⚪')
        body = "<text_tag color='turquoise'>工具结果</text_tag> **" + title + '**\n' + dot
        if detail:
            body += ' ' + detail
    else:
        body = '**' + title + '**'
        if detail:
            body += '\n' + detail
    return {'tag': 'markdown', 'content': body, 'text_size': 'normal'}


def progress_card(*, agent='小鱼', title='', entries=None, state='running', expanded=False,
                  page=0, truncated=False, started_at='', finished_at='', now_text='', run_key=''):
    """One collapsible card per execution, initial state folded."""
    raw_entries = list(entries or [])
    truncated = bool(truncated) or len(raw_entries) > PROGRESS_HISTORY_LIMIT
    entries = raw_entries[-PROGRESS_HISTORY_LIMIT:]
    label, color = PROGRESS_STATES.get(state, PROGRESS_STATES['running'])
    elapsed = _progress_elapsed(started_at, finished_at, now_text)
    summary = ('**' + html.escape(str(title), quote=False) + '**\n') if title else ''
    timing = ('耗时待核对' if state != 'running' and not finished_at else '用时 ' + str(elapsed) + ' 秒')
    summary += str(len(entries)) + ' 条过程记录 · ' + timing
    elements = [{'tag': 'markdown', 'content': summary},
                _progress_button('收起执行详情' if expanded else '展开执行详情',
                                 'progress:collapse' if expanded else 'progress:expand', run_key)]
    if expanded:
        pages = max(1, (len(entries) + PROGRESS_PAGE_SIZE - 1) // PROGRESS_PAGE_SIZE)
        page = min(max(0, int(page)), pages - 1)
        elements.append({'tag': 'hr'})
        slice_ = entries[page * PROGRESS_PAGE_SIZE:(page + 1) * PROGRESS_PAGE_SIZE]
        if not slice_:
            elements.append({'tag': 'markdown', 'content': '暂无过程记录。', 'text_size': 'normal'})
        for entry in slice_:
            if isinstance(entry, dict):
                elements.append(_progress_entry(entry))
        if truncated:
            elements.append({'tag': 'markdown',
                             'content': '仅保留最近 ' + str(PROGRESS_HISTORY_LIMIT) + ' 条过程记录。',
                             'text_size': 'normal'})
        if pages > 1:
            navigation = []
            if page > 0:
                navigation.append(_progress_button('上一页', 'progress:page', run_key, page - 1))
            navigation.append({'tag': 'markdown', 'content': '第 ' + str(page + 1) + '/' + str(pages) + ' 页',
                               'text_size': 'normal'})
            if page < pages - 1:
                navigation.append(_progress_button('下一页', 'progress:page', run_key, page + 1))
            elements.append({'tag': 'column_set', 'flex_mode': 'none',
                             'columns': [{'tag': 'column', 'width': 'auto', 'elements': navigation}]})
    return {
        'schema': '2.0',
        'config': {'wide_screen_mode': True, 'update_multi': True},
        'header': {'title': {'tag': 'plain_text', 'content': str(agent or '小鱼') + ' · ' + label},
                   'template': color},
        'body': {'elements': elements},
    }
