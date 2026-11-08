"""Small read payloads for the visible page; full records have detail endpoints."""
from reminder_core.dashboard import execution_metrics
from reminder_core.model_fallback import ModelFallback
from reminder_core.views import item_views, task_views


VIEWS = {'overview', 'work', 'auto', 'items', 'runs', 'settings', 'fish', 'bailong', 'daxiaojie', 'codex', 'claude', 'activity', 'timeline'}


def page_state(server, view):
    if view not in VIEWS:
        raise ValueError('页面不存在')
    store, repo = server.store, server.repository
    settings = store.settings()
    tunnel = server.tunnel.snapshot()
    data = {
        'settings': settings, 'summary': {}, 'items': [], 'reminders': [], 'runs': [],
        'busy': bool(server.worker and server.worker.poll() is None),
        'database': str(store.path), 'tunnel': tunnel, 'tunnel_url': tunnel['url'],
        'progress_events': [], 'sync_jobs': [], 'work_tasks': [], 'work_runs': [],
        'notifications': [], 'task_schedules': [], 'task_counts': {},
        'auto': {'tasks': [], 'turns': [], 'model': settings['model']},
        'task_view': {'definitions': [], 'executions': [], 'execution_count': 0},
        'model_policy': {'options': [], 'cooldowns': []},
    }
    if view in ('overview', 'items', 'runs'):
        data['items'] = item_views(store)
        data['reminders'] = store.list_rows('reminders', 300)
    if view in ('overview', 'runs'):
        data['work_tasks'] = [{k: v for k, v in row.items() if k not in ('params', 'result')}
                              for row in repo.rows('work_tasks')]
        data['notifications'] = repo.rows('work_notifications')
        data['sync_jobs'] = store.list_rows('reminder_jobs', 100)
    if view in ('overview', 'auto', 'runs'):
        data['auto'] = server.auto.summary()
    if view in ('overview', 'settings'):
        data['task_schedules'] = repo.rows('task_schedules')
    if view == 'overview':
        data['dashboard'] = execution_metrics(store)
    elif view == 'work':
        data['task_view'] = task_views(store)
    elif view == 'runs':
        with store.connect() as db:
            data['runs'] = [dict(row) for row in db.execute('''
                SELECT id,mode,status,started_at,finished_at,error,cost_usd,
                       COALESCE(json_array_length(result,'$.created'),0) AS created_count
                FROM runs ORDER BY started_at DESC LIMIT 200''')]
    elif view == 'settings':
        data['model_policy'] = ModelFallback(store).snapshot(settings)
    return data
