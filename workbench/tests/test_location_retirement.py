"""Upgrading removes IP-area maintenance without changing device positions or history."""
import datetime as dt
import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from store import Store
from core.location import LocationRepository
from reminder_core.repository import TaskRepository
from reminder_core.task_service import TaskService
from reminder_core.views import task_views


class RetiredAreaTests(unittest.TestCase):
    def test_upgrade_retires_queued_city_tasks_but_preserves_device_fixes_and_finished_records(self):
        with tempfile.TemporaryDirectory() as temp:
            store=Store(Path(temp)/'test.sqlite3');repo=TaskRepository(store)
            stamp=dt.datetime.now(dt.timezone(dt.timedelta(hours=8)))
            service=TaskService(repo,lambda:stamp)
            pending=service.create({'title':'旧城市定位','action':'notify','text':'fixture'})
            finished=service.create({'title':'旧城市定位历史','action':'notify','text':'fixture'})
            devices=[]
            for kind in ('phone','computer'):
                device=LocationRepository(store,lambda:stamp,kind=kind);device.enable('a'*32)
                # Synthetic test coordinates, not a measured user position.
                device.report({'device_id':'a'*32,'latitude':30.5,'longitude':104.1,'accuracy_m':30,
                    'coordinate_system':'GCJ-02','source':'amap-'+kind,'observed_at':stamp.isoformat()})
                devices.append((device,device.status()))
            with store.connect() as db:
                db.execute('CREATE TABLE user_area (id INTEGER PRIMARY KEY,area TEXT)')
                db.execute("INSERT INTO user_area VALUES(1,'{}')")
                db.execute("INSERT INTO task_schedules(id,title,action,params,next_at,daily_hour,daily_times) VALUES('current-area','更新大致位置','location','{}',?,10,'[\"10:40\",\"17:00\"]')",(stamp.isoformat(),))
                db.execute("UPDATE work_tasks SET action='location',notify=0 WHERE id IN (?,?)",(pending['id'],finished['id']))
                db.execute("UPDATE work_tasks SET status='completed' WHERE id=?",(finished['id'],))
            repo=TaskRepository(store)
            self.assertEqual(repo.get(pending['id'])['status'],'cancelled')
            self.assertEqual(repo.get(finished['id'])['status'],'completed')
            self.assertFalse([d for d in task_views(store)['definitions'] if d['action']=='location'])
            version=repo.get(pending['id'])['version']
            with store.connect() as db:
                self.assertIsNone(db.execute("SELECT 1 FROM task_schedules WHERE id='current-area'").fetchone())
                self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='user_area'").fetchone())
            for device,before in devices:self.assertEqual(device.status(),before)
            repo=TaskRepository(store)
            self.assertEqual(repo.get(pending['id'])['version'],version)
            with self.assertRaises(ValueError):TaskService(repo).create({'title':'不能重建城市定位','action':'location'},internal=True)


if __name__=='__main__':unittest.main()
