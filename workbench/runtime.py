"""Composition root: coordinate independent scheduler, worker and notifier modules."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import traceback

from store import BASE, Store, execution_lock, now
from reminder_core.repository import TaskRepository
from reminder_core.scheduler import Scheduler
from reminder_core.task_service import TaskService
from reminder_core.worker import Worker
from reminder_core.notifier import NotificationDispatcher
from core.application.scenes import ScheduleFlow


def components(db=None):
    store = Store(db)
    repository = TaskRepository(store)
    return store, repository, TaskService(repository)


def application_components(db=None, launch_ready=True):
    from app.application import Application
    from reminder_core.autocontinue import AutoContinue, kick_auto
    from reminder_core.execution.service import ExecutionService
    store, repository, tasks = components(db)
    return Application(store, repository, tasks, AutoContinue(store), ExecutionService(store),
        launch_work=kick_worker if launch_ready else lambda repo: None,
        launch_auto=kick_auto, launch_sync=kick_progress_sync,
        can_execute=lambda: os.name == 'nt' or bool(os.environ.get('REMINDER_ALLOW_LINUX_RUN')))


def kick_worker(repository):
    if not repository.has_ready():
        return None
    if os.name == "nt" and repository.store.path.resolve() == (BASE / "reminder.sqlite3").resolve():
        # An on-demand worker task has its own Windows process lifetime. The
        # minute dispatcher can finish immediately while a query keeps running.
        result = subprocess.run(["schtasks.exe", "/Run", "/TN", "Reminder Runtime Worker"],
                                capture_output=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)
        if result.returncode == 0:
            return "windows-task:Reminder Runtime Worker"
    # This is a process-launch adapter; neither scheduler nor executors launch
    # one another. The worker exits after consuming the current ready batch.
    log = open(BASE / "runtime-worker.log", "ab", buffering=0)
    env = os.environ | {"PYTHONIOENCODING": "utf-8", "REMINDER_DB": str(repository.store.path)}
    flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    try:
        proc = subprocess.Popen([sys.executable, str(BASE / "runtime.py"), "work"], cwd=str(BASE), env=env,
                                stdin=subprocess.DEVNULL, stdout=log, stderr=log, creationflags=flags,
                                start_new_session=os.name != "nt")
        return proc.pid
    finally:
        log.close()


def work(db=None):
    store, repository, service = components(db)
    lock_dir = store.path.parent / "worker-state"
    lock_dir.mkdir(exist_ok=True)
    with execution_lock(lock_dir):
        from reminder_core.execution.progress import ProgressMirror
        results = Worker(repository, service, progress=ProgressMirror.start).run_ready(limit=1)
        notifications = NotificationDispatcher(repository).flush(limit=5)
    return {"executions": results, "notifications": notifications}


def kick_progress_sync(store):
    """Run only due delivery cleanup in a separate process; never invoke a model."""
    with store.connect() as db:
        pending = db.execute("SELECT 1 FROM reminder_jobs WHERE status='pending' AND (retry_at IS NULL OR retry_at<=?) LIMIT 1", (now(),)).fetchone()
    if not pending:
        return None
    env = os.environ | {"PYTHONIOENCODING":"utf-8", "REMINDER_DB":str(store.path.resolve())}
    flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP if os.name == 'nt' else 0
    with (store.path.parent / 'progress-sync.log').open('ab', buffering=0) as log:
        proc = subprocess.Popen([sys.executable, str(BASE / 'progress.py'), 'retry'], cwd=str(BASE), env=env,
                                stdin=subprocess.DEVNULL, stdout=log, stderr=log, creationflags=flags,
                                start_new_session=os.name != 'nt')
    return proc.pid


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("init", "tick", "dispatch", "work", "status"))
    args = parser.parse_args()
    store, repository, service = components()
    if args.command == "init":
        repository.seed_scan_schedule()
        result = {"database": str(store.path), "schedules": repository.rows("task_schedules")}
    elif args.command in ("tick", "dispatch"):
        store.release_deferrals()
        result = ScheduleFlow(Scheduler(repository)).run()
        if args.command == "tick":
            result["worker_pid"] = kick_worker(repository)
            from reminder_core.autocontinue import kick_running
            result["auto_workers"] = kick_running(store)
            result["progress_sync_pid"] = kick_progress_sync(store)
    elif args.command == "work":
        result = work()
    else:
        result = {"counts": repository.counts(), "tasks": repository.rows("work_tasks"), "notifications": repository.rows("work_notifications")}
    if sys.stdout:
        print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        with open(BASE / "runtime-errors.log", "a", encoding="utf-8") as log:
            log.write(now() + "\n" + traceback.format_exc() + "\n")
        if sys.stderr:
            traceback.print_exc()
        raise SystemExit(1)
