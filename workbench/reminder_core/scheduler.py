"""Time-based dispatch only. No executor, notification, subprocess or network imports."""
import datetime as dt
from .settings import TZ


class Scheduler:
    def __init__(self, repository, clock=None):
        self.repository = repository
        self.clock = clock or (lambda: dt.datetime.now(TZ))

    def tick(self):
        stamp = self.clock()
        self.repository.recover_stale(stamp)
        generated = self.repository.materialize_schedules(stamp)
        ready = self.repository.dispatch_due(stamp)
        return {"generated": generated, "ready": ready, "checked_at": stamp.isoformat(timespec="seconds")}
