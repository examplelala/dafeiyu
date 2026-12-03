"""Small read payloads for the visible page; full records have detail endpoints."""
from reminder_core import inspection
from reminder_core.model_fallback import ModelFallback
from reminder_core.views import item_views, task_views


VIEWS = {'local-windows', 'overview', 'work', 'auto', 'items', 'inspection', 'runs', 'settings', 'fish', 'bailong', 'hakimi', 'daxiaojie', 'inbox', 'codex', 'claude', 'activity', 'timeline', 'files'}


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
        'inspection': None,
    }
    if view in ('overview', 'items'):
        data['items'] = item_views(store)
        data['reminders'] = store.list_rows('reminders', 300)
    if view == 'overview':
        data['work_tasks'] = [{k: v for k, v in row.items() if k not in ('params', 'result')}
                              for row in repo.rows('work_tasks')]
        data['notifications'] = repo.rows('work_notifications')
        data['sync_jobs'] = store.list_rows('reminder_jobs', 100)
    if view in ('overview', 'auto'):
        data['auto'] = server.auto.summary()
    if view in ('overview', 'inspection', 'runs'):
        data['inspection'] = inspection.status(store, limit=60 if view == 'runs' else 14)
    if view == 'work':
        data['task_view'] = task_views(store, include_inspection=False)
        data['research_tasks'] = [t for t in server.auto.summary()['tasks'] if t.get('task_kind') == 'research']
    elif view == 'settings':
        data['model_policy'] = ModelFallback(store).snapshot(settings)
    return data
