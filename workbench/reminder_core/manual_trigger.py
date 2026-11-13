"""Atomic, idempotent manual execution of an existing task definition."""
import datetime as dt
import hashlib
import json
import uuid

from .contracts import task_request
from .settings import TZ, parse_time


class TriggerConflict(ValueError):
    pass


def definition_owner(task, schedules):
    params = task['params']
    if isinstance(params, str):
        params = json.loads(params)
    if params.get('_definition_id'):
        return params['_definition_id']
    for schedule in schedules:
        if task['origin'] == 'schedule' and (task['request_key'] or '').startswith(schedule['id'] + ':'):
            return 'schedule:' + schedule['id']
    return 'task:' + task['id']


def trigger_definition(repository, definition_id, request_key, preview=False, stamp=None):
    if not isinstance(definition_id, str) or not definition_id.startswith(('schedule:', 'task:')):
        raise ValueError('请提供有效的任务标识')
    if not isinstance(request_key, str) or not 1 <= len(request_key) <= 120:
        raise ValueError('请提供有效的操作标识')
    if type(preview) is not bool:
        raise ValueError('preview 必须为布尔值')
    stamp = stamp or dt.datetime.now(TZ)
    value = stamp.isoformat(timespec='seconds')
    key = 'manual-trigger:' + request_key
    fingerprint = hashlib.sha256(json.dumps([definition_id, preview]).encode()).hexdigest()
    with repository.store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        schedules = [dict(r) for r in db.execute('SELECT * FROM task_schedules')]
        tasks = [repository.decode(r) for r in db.execute('SELECT * FROM work_tasks')]
        previous = next((t for t in tasks if t['request_key'] == key or t['params'].get('_trigger_key') == key), None)
        if previous:
            if previous['params'].get('_trigger_hash') != fingerprint:
                raise ValueError('同一操作标识不能用于不同任务或执行方式')
            return previous
        if definition_id.startswith('schedule:'):
            original = next((s for s in schedules if 'schedule:' + s['id'] == definition_id), None)
            if not original:
                raise ValueError('任务不存在')
            if not original['enabled']:
                raise ValueError('请先启用此周期任务')
            params = json.loads(original['params'])
            action, notify, item_id, attempts = original['action'], False, None, 1
            promote = False
        else:
            original = next((t for t in tasks if 'task:' + t['id'] == definition_id and definition_owner(t, schedules) == definition_id), None)
            if not original:
                raise ValueError('任务不存在')
            if original['status'] in ('cancelled', 'paused'):
                raise ValueError('已取消或暂缓的任务不能立即执行')
            params = dict(original['params'])
            action, notify, item_id, attempts = original['action'], bool(original['notify']), original['item_id'], original['max_attempts']
            promote = original['status'] in ('pending', 'ready', 'retry') and not preview
        if preview and action != 'scan':
            raise ValueError('仅事项检查支持预览')
        if action == 'scan' and not repository.store.settings()['enabled']:
            raise ValueError('检查待办已停用，请先在定时任务里启用')
        for task in tasks:
            same = definition_owner(task, schedules) == definition_id
            if (same or action == task['action'] == 'scan') and (task['status'] in ('ready', 'running', 'retry') or (task['status']=='pending' and parse_time(task['execute_at'])<=stamp)):
                if not (promote and task['id'] == original['id'] and task['status'] != 'running'):
                    raise TriggerConflict('已有同一任务排队或执行中，请查看执行记录')
        if item_id:
            item = db.execute('SELECT status FROM items WHERE item_id=?', (item_id,)).fetchone()
            if not item or item['status'] != 'open':
                raise ValueError('关联事项已完成、取消或暂缓，不能执行')
        if action == 'scan':
            params['apply'] = False if preview else params.get('apply', True)
        params.update(_definition_id=definition_id, _trigger_key=key, _trigger_hash=fingerprint, _manual=True)
        expiry = (stamp + dt.timedelta(hours=24)).isoformat(timespec='seconds')
        if promote:
            # Move the existing occurrence forward, so its original time cannot fire again.
            db.execute("UPDATE work_tasks SET status='ready',execute_at=?,expires_at=?,params=?,updated_at=? WHERE id=?",
                       (value, expiry, json.dumps(params, ensure_ascii=False), value, original['id']))
            return repository.decode(db.execute('SELECT * FROM work_tasks WHERE id=?', (original['id'],)).fetchone())
        # Validate the executable payload using the existing task contract.
        data = {k: v for k, v in params.items() if not k.startswith('_')}
        data.update(title=original['title'], action=action, notify=notify, max_attempts=attempts)
        spec = task_request(data, stamp, internal=True)
        params = spec['params'] | {k: v for k, v in params.items() if k.startswith('_')}
        task_id = str(uuid.uuid4())
        db.execute("INSERT INTO work_tasks(id,request_key,request_hash,title,action,params,execute_at,requested_for,expires_at,status,notify,item_id,origin,max_attempts,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,'ready',?,?, 'manual-trigger',?,?,?)",
                   (task_id, key, fingerprint, original['title'], action, json.dumps(params, ensure_ascii=False),
                    value, value, expiry, notify, item_id, attempts, value, value))
        return repository.decode(db.execute('SELECT * FROM work_tasks WHERE id=?', (task_id,)).fetchone())
