"""Read-only future timeline across items, reminders, tasks and AI rounds."""
import datetime as dt

from .settings import TZ, parse_time
from .views import task_views
from . import inspection

MAX_DAYS = 365
MAX_EVENTS = 500


def _inspection_line(store):
    """One line on how 检查待办 last went, instead of its full description."""
    health = inspection.status(store, limit=1)
    if health['failure_streak']:
        return f"最近 {health['failure_streak']} 次检查失败"
    last = health['last_success']
    if not last:
        return '尚未完成过检查'
    stamp = parse_time(last['started_at']).astimezone(TZ).strftime('%m/%d %H:%M')
    return f"上次 {stamp} 检查完成" + (' · ' + last['summary'] if last['summary'] else '')

def _event(at, kind, title, *, source_id, link_kind, link_id, detail='',
           status='', action='', item_id=None):
    return {
        'id': f'{kind}:{source_id}:{at}',
        'at': at,
        'kind': kind,
        'title': title,
        'detail': detail,
        'status': status,
        'action': action,
        'source_id': source_id,
        'link_kind': link_kind,
        'link_id': link_id,
        'item_id': item_id,
    }


def build(store, days=30, limit=MAX_EVENTS, stamp=None):
    """Return the next events in the selected window without mutating storage."""
    if type(days) is not int or not 1 <= days <= MAX_DAYS:
        raise ValueError(f'时间范围应为 1–{MAX_DAYS} 天')
    if type(limit) is not int or not 1 <= limit <= MAX_EVENTS:
        raise ValueError(f'时间线数量应为 1–{MAX_EVENTS}')
    stamp = stamp or dt.datetime.now(TZ)
    end = stamp + dt.timedelta(days=days)

    with store.connect() as db:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        items = {row['item_id']: dict(row) for row in db.execute(
            'SELECT item_id,title,status,deadline FROM items')}
        reminders = [dict(row) for row in db.execute(
            "SELECT id,item_id,title,notify_at,status FROM reminders "
            "WHERE status IN ('scheduled','legacy')")]
        muted = {row['reminder_id'] for row in db.execute(
            "SELECT reminder_id FROM reminder_jobs "
            "WHERE operation='mute' AND status IN ('pending','blocked')")}
        task_items = {
            row['id']: row['item_id']
            for row in db.execute('SELECT id,item_id FROM work_tasks')
        }
        auto_tasks = ([dict(row) for row in db.execute(
            "SELECT id,title,status,next_at,rounds FROM auto_tasks "
            "WHERE status='running' AND next_at IS NOT NULL")]
            if 'auto_tasks' in tables else [])

    events = []

    def add(event):
        try:
            at = parse_time(event['at'])
        except (TypeError, ValueError):
            return
        if stamp <= at <= end:
            event['at'] = at.isoformat(timespec='seconds')
            events.append(event)

    for item in items.values():
        if item['status'] not in ('open', 'deferred'):
            continue
        if item.get('deadline'):
            add(_event(
                item['deadline'], 'item_deadline', item['title'],
                source_id=item['item_id'], link_kind='item', link_id=item['item_id'],
                detail='事项截止时间', status=item['status'], item_id=item['item_id']))

    for reminder in reminders:
        item = items.get(reminder['item_id'])
        if not item or item['status'] not in ('open', 'deferred') or reminder['id'] in muted:
            continue
        detail = '关联事项提醒'
        if reminder.get('title') and reminder['title'] != item['title']:
            detail += ' · ' + reminder['title']
        add(_event(
            reminder['notify_at'], 'item_reminder', item['title'],
            source_id=reminder['id'], link_kind='item', link_id=item['item_id'],
            detail=detail, status=reminder['status'], item_id=item['item_id']))

    for definition in task_views(store, limit=1)['definitions']:
        at = definition.get('next_at')
        if not at:
            continue
        kind = 'schedule' if definition.get('kind') == 'schedule' else 'work_task'
        action = definition.get('action') or ''
        source_id = definition.get('schedule_id') or (definition.get('task_id') or definition['id'])
        item_id = task_items.get(definition.get('task_id'))
        if item_id and items.get(item_id, {}).get('status') not in ('open', 'deferred'):
            continue
        detail = definition.get('description') or ''
        if action == inspection.ACTION:
            detail = _inspection_line(store)
        add(_event(
            at, kind, definition.get('display_title') or definition.get('title') or definition['id'],
            source_id=source_id, link_kind='definition', link_id=definition['id'],
            detail=detail,
            status=definition.get('active_status') or definition.get('status') or '',
            action=action, item_id=item_id))

    for task in auto_tasks:
        add(_event(
            task['next_at'], 'auto_task', task.get('title') or 'AI 任务',
            source_id=task['id'], link_kind='auto', link_id=task['id'],
            detail=f"第 {task.get('rounds', 0)} 轮后继续",
            status=task.get('status') or '', action='auto'))

    events.sort(key=lambda event: (event['at'], event['kind'], event['id']))
    counts = {}
    for event in events:
        counts[event['kind']] = counts.get(event['kind'], 0) + 1
    return {
        'events': events[:limit],
        'total': len(events),
        'truncated': len(events) > limit,
        'counts': counts,
        'days': days,
        'window_start': stamp.isoformat(timespec='seconds'),
        'window_end': end.isoformat(timespec='seconds'),
    }
