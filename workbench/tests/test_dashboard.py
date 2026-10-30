import datetime as dt
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from store import Store
from reminder_core.autocontinue import AutoContinue
from reminder_core.repository import TaskRepository
from reminder_core.dashboard import execution_metrics
from reminder_core.settings import TZ


class TestDashboard(unittest.TestCase):
    def test_zero_days_and_real_rounds_are_distinct(self):
        with tempfile.TemporaryDirectory() as folder:
            store=Store(Path(folder)/'test.sqlite3')
            auto=AutoContinue(store)
            TaskRepository(store)
            task=auto.create({'title':'测试','prompt':'目标','cwd':folder})
            auto.update(task['id'],rounds=24)
            with store.connect() as db:
                for number, stamp, status in [(1,'2026-10-28T00:30:00+08:00','completed'),(2,'2026-10-27T23:00:00Z','failed'),(3,'2026-10-20T10:00:00+08:00','completed')]:
                    db.execute('INSERT INTO auto_turns(id,task_id,round,status,started_at) VALUES(?,?,?,?,?)',(str(number),task['id'],number,status,stamp))
            metrics=execution_metrics(store,dt.datetime(2026,10,28,12,tzinfo=TZ))
            self.assertEqual(len(metrics['days']),7)
            self.assertEqual(metrics['ai_total'],24)
            self.assertEqual(metrics['week_total'],2)
            self.assertEqual(metrics['week_failed'],1)
            self.assertEqual(metrics['days'][-1]['ai'],2)
            self.assertEqual(metrics['days'][0]['ai'],0)
