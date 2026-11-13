"""Read models: one item owns its notices; one task owns its executions."""
import datetime as dt
import json

from .settings import TZ, parse_time
from .manual_trigger import definition_owner
from . import cadence
from . import inspection


def item_views(store, stamp=None):
    stamp = stamp or dt.datetime.now(TZ)
    with store.connect() as db:
        items = [dict(r) for r in db.execute('SELECT * FROM items ORDER BY updated_at DESC')]
        reminders = [dict(r) for r in db.execute('SELECT * FROM reminders ORDER BY notify_at DESC')]
        jobs = [dict(r) for r in db.execute("SELECT item_id,reminder_id,operation FROM reminder_jobs WHERE status IN ('pending','blocked')")]
        pending = {r['item_id'] for r in jobs}
        muted = {r['reminder_id'] for r in jobs if r['operation']=='mute'}
        deciding = {i['item_id'] for i in items if cadence.needs_decision(db, i, stamp)}
    for item in items:
        history = [r for r in reminders if r['item_id'] == item['item_id']]
        future = [r['notify_at'] for r in history if r['status'] in ('scheduled','legacy') and r['id'] not in muted and parse_time(r['notify_at']) >= stamp]
        item['is_completed'] = item['status'] == 'completed'
        item['is_following'] = item['status'] in ('open','deferred')
        item['next_reminder_at'] = min(future) if future and item['is_following'] else None
        item['reminder_count'] = len(history)
        item['reminder_sync_pending'] = item['item_id'] in pending
        item['notice_history'] = history[:20]
        item['needs_decision'] = item['item_id'] in deciding
    return items


def _daily_times(schedule):
    try:
        value = json.loads(schedule.get('daily_times') or '[]')
        if isinstance(value, list) and value:
            return value
    except (TypeError, ValueError):
        pass
    return ['%02d:00' % int(schedule['daily_hour'])]


def task_views(store, limit=200, include_inspection=True):
    with store.connect() as db:
        schedules = [dict(r) for r in db.execute('SELECT * FROM task_schedules ORDER BY title')]
        tasks = [dict(r) for r in db.execute('SELECT id,title,action,params,origin,request_key,status,execute_at,requested_for,notify FROM work_tasks ORDER BY created_at DESC')]
        runs = [dict(r) for r in db.execute('SELECT id,task_id,status,started_at,finished_at,error,cost_usd FROM work_runs ORDER BY started_at DESC')]
    settings = store.settings()
    definitions = {}
    for schedule in schedules:
        key = 'schedule:' + schedule['id']
        enabled = bool(schedule['enabled'])
        if schedule['id'] == inspection.SCHEDULE_ID:
            enabled = enabled and settings['enabled']
        definitions[key] = {'id':key, 'title':schedule['title'], 'action':schedule['action'],
                            'kind':'schedule','enabled':enabled, 'status':'enabled' if enabled else 'disabled',
                            'schedule_id':schedule['id'],'daily_hour':schedule['daily_hour'],
                            'daily_times':_daily_times(schedule),
                            'next_at':schedule['next_at'] if enabled else None,'run_count':0,'last_run':None,
                            'params':json.loads(schedule['params']), 'notify':False}
    ownership = {}
    for task in tasks:
        key = definition_owner(task, schedules)
        ownership[task['id']] = key
        if key != 'task:' + task['id']:
            continue
        # A one-off task is still a definition after it has executed.
        active = task['status'] in ('pending','ready','running','retry','paused')
        definitions[key] = {'id':key,'title':task['title'],'action':task['action'],'kind':'once',
                            'task_id':task['id'],'status':task['status'],'enabled':active,
                            'next_at':task['execute_at'] if active else None,
                            'requested_for':task['requested_for'],'run_count':0,'last_run':None,
                            'origin':task['origin']}
        definitions[key]['params'] = json.loads(task['params'])
        definitions[key]['notify'] = bool(task['notify'])
    for definition in definitions.values():
        active = next((t for t in tasks if ownership[t['id']] == definition['id'] and t['status'] in ('ready','running','retry')), None)
        definition['active_task_id'] = active['id'] if active else None
        definition['active_status'] = active['status'] if active else None
        definition['can_trigger'] = not active and (definition['enabled'] if definition['kind']=='schedule' else definition['status'] not in ('cancelled','paused'))
        if definition['action']=='scan' and not settings['enabled']:
            definition['can_trigger'] = False
        definition.update(describe_task(definition, settings))
    for run in runs:
        key = ownership.get(run['task_id'])
        if key not in definitions:
            continue
        run['definition_id'] = key
        run['title'] = definitions[key]['title']
        definitions[key]['run_count'] += 1
        if definitions[key]['last_run'] is None:
            definitions[key]['last_run'] = run
    result = list(definitions.values())
    if not include_inspection:
        # 检查待办 has its own page; the task list keeps only user-created work.
        hidden = {d['id'] for d in result if d['action'] == inspection.ACTION}
        result = [d for d in result if d['id'] not in hidden]
        runs = [r for r in runs if r.get('definition_id') not in hidden and ownership.get(r['task_id']) not in hidden]
    return {'definitions':result, 'executions':runs[:limit], 'execution_count':len(runs)}


def execution_view(store, execution_id):
    with store.connect() as db:
        row = db.execute('SELECT id,task_id,status,started_at,finished_at,result,error,cost_usd FROM work_runs WHERE id=?',(execution_id,)).fetchone()
        if row is None:
            return None
        result = dict(row)
        result['result'] = json.loads(result['result'])
        task = db.execute('SELECT id,title,action,params,item_id FROM work_tasks WHERE id=?',(row['task_id'],)).fetchone()
        result['task'] = dict(task) if task else None
        if result['task']:
            result['task']['params'] = json.loads(result['task']['params'])
        schedules = db.execute('SELECT id FROM task_schedules').fetchall()
        owner = db.execute('SELECT id,params,origin,request_key FROM work_tasks WHERE id=?',(row['task_id'],)).fetchone()
        result['definition_id'] = definition_owner(dict(owner), schedules) if owner else None
        result['manual'] = bool(json.loads(owner['params']).get('_manual')) if owner else False
        result['notifications'] = [dict(r) for r in db.execute('SELECT * FROM work_notifications WHERE run_id=? ORDER BY created_at',(execution_id,))]
    return result


def describe_task(task, settings):
    params = task.get('params') or {}
    config = settings | (params.get('overrides') or {})
    if task['action'] == 'scan':
        apply = params.get('apply', True)
        return {
            'display_title':inspection.display_title(task),
            'description':f"读取招聘记录、飞书任务和日历、两个 163 邮箱最近 {config['mail_lookback_days']} 天的邮件，以及最近 {config['lookback_hours']} 小时的对话，检查未来 {config['horizon_hours']} 小时内需要关注的事项。",
            'source_description':'秋招投递记录、飞书任务、飞书日历、主邮箱与备用邮箱（163，只读，验证码等敏感内容已隐藏）、Codex 与 Claude 对话，以及已有事项和提醒。',
            'effect_description':('结合已有记录去重，更新事项台账，为符合规则的事项安排飞书日历提醒；结果保存在执行记录中。' if apply else '保存分析结果供查看，不更新事项或创建提醒。'),
            'trigger_effect':('现在检查并按规则安排提醒。原定时安排保留。' if task['kind']=='schedule' else '现在重新检查并按规则安排提醒。') if apply else '现在执行一次预览，仅保存分析结果。',
        }
    if task['action'] == 'query':
        effect = '查询结果保存到执行记录，并发送给当前登录用户本人飞书。' if task.get('notify') else '查询结果保存到执行记录，不发送飞书通知。'
        return {'display_title':task['title'], 'description':'查询：'+params.get('question',''),
                'source_description':'仅查询下方列出的公开来源网页。', 'effect_description':effect,
                'trigger_effect':'现在读取来源并回答查询问题。'+('完成后通知本人飞书。' if task.get('notify') else '')}
    return {'display_title':task['title'], 'description':'发送通知：'+params.get('text',''),
            'source_description':'使用创建任务时填写的通知内容，不查询网页或调用模型。',
            'effect_description':'将通知内容发送给当前登录用户本人飞书，并保留发送记录。',
            'trigger_effect':'现在发送一条飞书通知。已执行过的任务会再次发送；尚未到期的任务将提前发送，原时间不再重复。'}
