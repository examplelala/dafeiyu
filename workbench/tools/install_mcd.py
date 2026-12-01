#!/usr/bin/env python3
"""Install the McDonald's daily check in the Windows workbench; optional silent smoke run."""
import argparse
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mcd_check import DEFAULT_CONFIG
from reminder_core.settings import BASE, now


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--check', action='store_true', help='Also run a silent check without consuming notification state')
    parser.add_argument('--phone-location', action='store_true', help='Use the latest valid shared phone fix')
    parser.add_argument('--db', type=Path, default=BASE / 'reminder.sqlite3')
    args = parser.parse_args()
    if not args.apply:
        print(json.dumps({'action': 'mcd', 'times': ['10:50'], 'config': DEFAULT_CONFIG}, ensure_ascii=False))
        return
    if os.name != 'nt' and args.db.resolve() == (BASE / 'reminder.sqlite3').resolve():
        parser.error('正式任务请通过 Windows Python 安装；WSL 仅允许独立测试数据库')
    from store import Store
    from reminder_core.repository import TaskRepository
    from reminder_core.task_service import TaskService
    from reminder_core.worker import Worker
    from reminder_core.manual_trigger import trigger_definition
    store = Store(args.db)
    repository = TaskRepository(store)
    schedule = repository.create_mcd_schedule()
    if args.phone_location:
        schedule = repository.use_mcd_phone_location()
    result = {'schedule': schedule}
    if args.check:
        mode = json.loads(schedule['params'])['mcd'].get('location_mode', 'fixed')
        task = trigger_definition(repository, 'schedule:' + schedule['id'], 'mcd-install-check:' + now()[:10] + ':' + mode)
        Worker(repository, TaskService(repository)).run_ready(limit=1, task_id=task['id'])
        saved = repository.get(task['id'])
        result['check'] = {k: saved[k] for k in ('id', 'status', 'notify', 'result', 'error')}
        if saved['status'] != 'completed':
            print(json.dumps(result, ensure_ascii=False))
            raise SystemExit(2)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
