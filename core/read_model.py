"""Read-only projections of the workbench database.

The pet and any other display surface consume these shapes instead of writing
their own SQL, so a schema change only has to be reflected here.
"""
from contextlib import closing
import json
import sqlite3
from pathlib import Path


def _connect(path):
    return closing(sqlite3.connect('file:' + Path(path).as_posix() + '?mode=ro', uri=True, timeout=3))


def settings(path):
    with _connect(path) as db:
        return {key: json.loads(value) for key, value in db.execute('SELECT key,value FROM settings')}


def snapshot(path):
    with _connect(path) as db:
        db.row_factory = sqlite3.Row
        def rows(sql):
            return [dict(row) for row in db.execute(sql)]
        return {
            'items': rows("SELECT item_id,title,status,deadline,notify_at,progress_note FROM items WHERE status IN ('open','deferred') ORDER BY updated_at DESC LIMIT 25"),
            'tasks': rows("SELECT id,title,action,status,execute_at,error FROM work_tasks ORDER BY created_at DESC LIMIT 15"),
            'runs': rows("SELECT id,task_id,status,started_at,finished_at,error,result FROM work_runs ORDER BY started_at DESC LIMIT 10"),
            'auto': rows("SELECT id,title,status,rounds,max_rounds,error,last_result FROM auto_tasks ORDER BY updated_at DESC LIMIT 10"),
            'notices': rows("SELECT id,task_id,status,text,created_at FROM work_notifications ORDER BY created_at DESC LIMIT 10"),
            'reminders': rows("SELECT id,title,status,notify_at FROM reminders ORDER BY notify_at DESC LIMIT 15"),
        }
