"""检查待办 as its own module: one place for its identity, naming and health.

It still runs through the shared work queue (work_tasks / work_runs) for retries,
locking and execution records; this module only owns how it is described and read.
"""
import datetime as dt
import json

from .settings import TZ, parse_time

SCHEDULE_ID = 'nightly-scan'
DEFINITION_ID = 'schedule:' + SCHEDULE_ID
ACTION = 'scan'
TITLE = '检查待办'
SOURCE_LABELS = {
    'tracker': '招聘记录', 'tasks': '飞书任务', 'calendar': '飞书日历',
    'mail_primary': '主邮箱', 'mail_secondary': '备用邮箱',
    'codex': 'Codex 对话', 'claude': 'Claude 对话',
}
CONFIG_KEYS = ('horizon_hours', 'max_per_run')
SUCCESS = ('completed', 'partial')
FAILURE = ('failed', 'interrupted')


def is_inspection(task):
    return (task or {}).get('action') == ACTION


def _params(task):
    params = (task or {}).get('params') or {}
    if isinstance(params, str):
        try:
            params = json.loads(params)
        except ValueError:
            params = {}
    return params if isinstance(params, dict) else {}


def display_title(task):
    """Every scan, whatever its stored legacy title, is shown as 检查待办."""
    if not is_inspection(task):
        return task.get('title', '')
    return TITLE + ('（预览）' if _params(task).get('apply') is False else '')


def result_summary(result, status=None):
    """One readable line for a scan result instead of its raw JSON."""
    if not isinstance(result, dict):
        return ''
    if result.get('paused'):
        return '检查待办已停用，本次未检查'
    if result.get('status') == 'expired':
        return result.get('summary') or '已错过补跑时间，本次未检查'
    created = len(result.get('created') or [])
    updates = len(result.get('state_updates') or [])
    followups = len((result.get('followups') or {}).get('created') or [])
    parts = []
    if created:
        parts.append(f'新增 {created} 条提醒')
    if followups:
        parts.append(f'安排 {followups} 项后续跟进')
    if updates:
        parts.append(f'记录 {updates} 条事项进展')
    rejected = len(result.get('evidence_rejections') or [])
    if not parts and not rejected and ('created' in result or 'candidates' in result):
        parts.append('没有需要新安排的提醒')
    if rejected:
        parts.append(f'拦截 {rejected} 条证据不足的建议')
    if result.get('withheld_actions'):
        parts.append('相关后续通知暂未执行')
    errors = result.get('errors') or []
    if errors:
        parts.append(f'{len(errors)} 处处理异常')
    return ' · '.join(parts)


def _decode(value, default):
    try:
        data = json.loads(value) if isinstance(value, str) else value
    except ValueError:
        return default
    return data if isinstance(data, type(default)) else default


def _times(row):
    times = _decode(row['daily_times'] if row else None, [])
    if not times and row:
        times = ['%02d:00' % int(row['daily_hour'])]
    return times


def status(store, stamp=None, limit=30):
    """Health of 检查待办: switch, schedule, last result, failures and per-source reads."""
    stamp = stamp or dt.datetime.now(TZ)
    settings = store.settings()
    with store.connect() as db:
        schedule = db.execute('SELECT * FROM task_schedules WHERE id=?', (SCHEDULE_ID,)).fetchone()
        rows = [dict(r) for r in db.execute(
            'SELECT id,mode,status,started_at,finished_at,error,sources,result FROM runs '
            'ORDER BY started_at DESC LIMIT 200')]
        active = db.execute(
            "SELECT status,execute_at FROM work_tasks WHERE action=? AND status IN ('ready','running','retry') "
            "ORDER BY execute_at LIMIT 1", (ACTION,)).fetchone()
    enabled = bool(schedule and schedule['enabled'] and settings['enabled'])
    runs = []
    for row in rows:
        result = _decode(row.pop('result'), {})
        sources = _decode(row.pop('sources'), {})
        row.update(apply=row['mode'] == 'APPLY', created_count=len(result.get('created') or []),
                   summary=result_summary(result, row['status']), sources=sources)
        runs.append(row)
    routine = [r for r in runs if r['apply'] and r['status'] != 'running']
    streak = 0
    for run in routine:
        if run['status'] not in FAILURE:
            break
        streak += 1
    last_success = next((r for r in routine if r['status'] in SUCCESS), None)
    # Source health comes from the newest completed check; a run that failed midway
    # never reached some sources, so it would hide them rather than report them.
    read = next((r for r in runs if r['status'] in SUCCESS and r['sources']), None) or         next((r for r in runs if r['status'] != 'running' and r['sources']), None)
    sources = [{'key': key, 'label': value.get('label') or SOURCE_LABELS.get(key, key), 'ok': bool(value.get('ok')),
                'error': str(value.get('error') or '')[:300]}
               for key, value in (read['sources'] if read else {}).items() if isinstance(value, dict)]
    last = runs[0] if runs else None
    issues = []
    if streak:
        latest = routine[0]
        issues.append({'kind': 'failure', 'title': f'检查待办连续 {streak} 次失败' if streak > 1 else '检查待办上次失败',
                       'detail': (latest['error'] or '未记录原因')[:200], 'at': latest['started_at'],
                       'since': routine[streak - 1]['started_at'], 'run_id': latest['id']})
    failed_sources = [s for s in sources if not s['ok']]
    if failed_sources and read and read['status'] in SUCCESS:
        issues.append({'kind': 'sources', 'title': '、'.join(s['label'] for s in failed_sources) + ' 读取失败',
                       'detail': '这部分内容本次没有读到，可能有遗漏', 'at': read['started_at'], 'run_id': read['id']})
    stale = None
    if enabled and last_success:
        try:
            hours = (stamp - parse_time(last_success['started_at'])).total_seconds() / 3600
            stale = round(hours, 1)
        except (TypeError, ValueError):
            pass
    return {
        'id': DEFINITION_ID, 'schedule_id': SCHEDULE_ID, 'title': TITLE, 'enabled': enabled,
        'times': _times(schedule), 'next_at': schedule['next_at'] if enabled and schedule else None,
        'config': {key: settings[key] for key in CONFIG_KEYS},
        'running': bool(active and active['status'] in ('ready', 'running')),
        'retry_at': active['execute_at'] if active and active['status'] == 'retry' else None,
        'last_run': last, 'last_success': last_success,
        'hours_since_success': stale, 'failure_streak': streak,
        'sources': sources, 'sources_at': read['started_at'] if read else None,
        'issues': issues, 'runs': runs[:limit], 'run_count': len(runs),
    }
