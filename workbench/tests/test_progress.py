import datetime as dt
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from progress import record_progress, sync_pending
from reminder_sync import SyncError, sync_reminder
from store import DEFAULTS, Store, TZ
import runner

STAMP = dt.datetime(2026, 10, 26, 3, tzinfo=TZ)
FUTURE = "2026-10-27T10:00:00+08:00"
LATER = "2026-10-28T11:00:00+08:00"


class TestProgress(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / "data.sqlite3")
        self.item = {"item_id": "job:one", "title": "确认面试安排", "why_now": "需要确认", "source": "用户对话", "deadline": None, "notify_at": FUTURE}
        self.store.upsert_item(self.item)
        self.calls = []
        with self.store.connect() as db:
            db.execute("INSERT INTO reminders(id,item_id,idempotency_key,title,description,notify_at,created_at,updated_at,status,resource_type,resource_id) VALUES('reminder-one','job:one','original','确认面试安排','item_id：job:one',?,?,?,'scheduled','calendar','event_0')", (FUTURE, STAMP.isoformat(), STAMP.isoformat()))

    def payload(self, action="complete", **kwargs):
        return {"item_id": "job:one", "action": action, "evidence": "用户明确反馈进展", "source": "conversation:test:message:1", "observed_at": STAMP.isoformat(), **kwargs}

    def record(self, action="complete", **kwargs):
        return record_progress(self.store, self.payload(action, **kwargs), apply=True, stamp=STAMP)

    def sync(self, row, operation, target):
        self.calls.append((row["id"], operation, target))
        return {"resource_id": row.get("resource_id") or "new_event_0"}

    def test_completion_commits_before_remote_sync(self):
        self.record()
        self.assertEqual(self.store.list_rows("items")[0]["status"], "completed")
        self.assertEqual(self.store.list_rows("reminder_jobs")[0]["status"], "pending")
        result = sync_pending(self.store, self.sync, STAMP)
        self.assertEqual(len(result["synced"]), 1)
        self.assertEqual(self.store.list_rows("reminders")[0]["status"], "suppressed")
        self.assertEqual(self.store.list_rows("progress_events")[0]["evidence"], "用户明确反馈进展")

    def test_failure_keeps_completed_state_and_retries(self):
        self.record()
        def broken(*args):
            raise RuntimeError("offline")
        result = sync_pending(self.store, broken, STAMP)
        self.assertTrue(result["errors"])
        self.assertEqual(self.store.list_rows("items")[0]["status"], "completed")
        self.assertFalse(sync_pending(self.store, self.sync, STAMP)["synced"])
        result = sync_pending(self.store, self.sync, STAMP + dt.timedelta(minutes=11))
        self.assertTrue(result["synced"])
        self.assertEqual(self.store.list_rows("reminder_jobs")[0]["attempts"], 2)

    def test_cancel_and_indefinite_postpone(self):
        self.record("cancel")
        self.assertEqual(self.store.list_rows("items")[0]["status"], "cancelled")
        with self.assertRaises(ValueError):
            self.record("postpone")
        self.record("reopen", request_key="reopen")
        self.record("postpone", request_key="defer")
        self.assertEqual(self.store.list_rows("items")[0]["status"], "deferred")
        self.assertIsNone(self.store.list_rows("items")[0]["not_before"])

    def test_reschedule_updates_existing_resource(self):
        self.record("postpone", notify_at=LATER)
        result = sync_pending(self.store, self.sync, STAMP)
        self.assertEqual(len(result["synced"]), 1)
        self.assertEqual(self.calls, [("reminder-one", "reschedule", LATER)])
        rows = self.store.list_rows("reminders")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["notify_at"], LATER)

    def test_repeated_feedback_and_retry_are_idempotent(self):
        one = self.record(request_key="stable-feedback")
        two = self.record(request_key="stable-feedback")
        self.assertEqual(one["event_id"], two["event_id"])
        self.assertTrue(two["duplicate"])
        sync_pending(self.store, self.sync, STAMP)
        sync_pending(self.store, self.sync, STAMP)
        self.assertEqual(len(self.calls), 1)
        with self.assertRaises(ValueError):
            self.record("cancel", request_key="stable-feedback")

    def test_older_feedback_cannot_override_newer_progress(self):
        self.record("progress")
        older = self.payload("complete", observed_at=(STAMP - dt.timedelta(hours=1)).isoformat())
        result = record_progress(self.store, older, True, "scan", STAMP)
        self.assertTrue(result["ignored"])
        self.assertEqual(self.store.list_rows("items")[0]["status"], "open")

    def test_partial_progress_does_not_cancel_pending_reschedule(self):
        self.record("postpone", notify_at=LATER)
        self.record("progress", request_key="partial-progress")
        result = sync_pending(self.store, self.sync, STAMP)
        self.assertTrue(result["synced"])
        self.assertEqual(self.calls[0][1], "reschedule")
        self.assertEqual(self.store.list_rows("items")[0]["status"], "deferred")

    def test_new_feedback_supersedes_unsynced_old_change(self):
        self.record("postpone", notify_at=LATER)
        self.record("cancel", request_key="cancel-later")
        sync_pending(self.store, self.sync, STAMP)
        self.assertEqual([x[1] for x in self.calls], ["mute"])
        self.assertEqual({x["status"] for x in self.store.list_rows("reminder_jobs")}, {"done", "superseded"})

    def test_preview_has_no_business_writes(self):
        result = record_progress(self.store, self.payload(), False, stamp=STAMP)
        self.assertTrue(result["preview"])
        self.assertFalse(self.store.list_rows("progress_events"))
        self.assertFalse(self.store.list_rows("reminder_jobs"))
        self.assertEqual(self.store.list_rows("items")[0]["status"], "open")

    def test_past_notifications_are_not_mutated(self):
        with self.store.connect() as db:
            db.execute("UPDATE reminders SET notify_at='2026-10-25T10:00:00+08:00'")
        self.record()
        self.assertFalse(self.store.list_rows("reminder_jobs"))

    def test_blocked_sync_is_not_automatically_retried(self):
        self.record()
        def blocked(*args):
            raise SyncError("ownership mismatch", blocked=True)
        sync_pending(self.store, blocked, STAMP)
        sync_pending(self.store, self.sync, STAMP + dt.timedelta(days=1), force=True)
        self.assertFalse(self.calls)
        self.assertEqual(self.store.list_rows("reminder_jobs")[0]["status"], "blocked")

    def test_nightly_candidate_cannot_reopen_or_reschedule_user_state(self):
        self.record("postpone", notify_at=LATER)
        run_id = self.store.start_run("APPLY", DEFAULTS)
        def forbidden(*args):
            self.fail("Unexpected new reminder")
        result = runner.process_plan(self.store, run_id, {"candidates": [self.item], "state_updates": []}, DEFAULTS, True, STAMP, forbidden)
        self.assertFalse(result["created"])
        self.assertEqual(self.store.list_rows("items")[0]["notify_at"], LATER)
        self.store.release_deferrals(STAMP + dt.timedelta(days=3))
        self.assertEqual(self.store.list_rows("items")[0]["status"], "open")

    def test_explicit_notification_without_old_reminder_creates_one_reserved_row(self):
        with self.store.connect() as db:
            db.execute("DELETE FROM reminders")
        self.record("postpone", notify_at=LATER)
        sync_pending(self.store, self.sync, STAMP)
        rows = self.store.list_rows("reminders")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["resource_id"], "new_event_0")
        self.assertEqual(self.calls[0][1], "schedule")

    def test_unknown_items_and_future_feedback_rejected(self):
        for p in (self.payload(item_id="unknown"), self.payload(observed_at=(STAMP + dt.timedelta(days=1)).isoformat()), self.payload(evidence="")):
            with self.assertRaises(ValueError):
                record_progress(self.store, p, True, stamp=STAMP)
        self.assertFalse(self.store.list_rows("progress_events"))


class TestSyncAdapter(unittest.TestCase):
    def setUp(self):
        self.row = {"item_id": "job:one", "resource_id": "event_0", "resource_type": "calendar"}
        self.resource = {"description": "item_id：job:one", "status": "confirmed", "start_time": {"timestamp": "1793066400"}, "end_time": {"timestamp": "1793066460"}, "reminders": [{"minutes": 0}]}

    def test_calendar_mute_is_verified_and_repeat_safe(self):
        muted = self.resource | {"reminders": []}
        with patch("reminder_sync.call", side_effect=[{"event": self.resource}, {}, {"event": muted}]) as call:
            sync_reminder(self.row, "mute")
            self.assertEqual(call.call_args_list[1].args[1], {"reminders": []})
        with patch("reminder_sync.call", return_value={"event": muted}) as call:
            sync_reminder(self.row, "mute")
            self.assertEqual(call.call_count, 1)

    def test_unrelated_resource_never_mutated(self):
        resource = self.resource | {"description": "someone else's meeting"}
        with patch("reminder_sync.call", return_value={"event": resource}) as call:
            with self.assertRaises(SyncError) as error:
                sync_reminder(self.row, "mute")
            self.assertTrue(error.exception.blocked)
            self.assertEqual(call.call_count, 1)

    def test_calendar_reschedule_preserves_duration(self):
        target = str(int(dt.datetime.fromisoformat(LATER).timestamp()))
        confirmed = self.resource | {"start_time": {"timestamp": target}, "end_time": {"timestamp": str(int(target)+60)}}
        with patch("reminder_sync.call", side_effect=[{"event": self.resource}, {}, {"event": confirmed}]) as call:
            sync_reminder(self.row, "reschedule", LATER)
            body = call.call_args_list[1].args[1]
            self.assertEqual(int(body["end_time"]["timestamp"]) - int(body["start_time"]["timestamp"]), 60)

    def test_legacy_task_mute_and_readback(self):
        row = self.row | {"resource_type": "task", "resource_id": "guid-one"}
        task = {"description": "item_id：job:one", "status": "todo", "reminders": [{"relative_fire_minute": 0}]}
        with patch("reminder_sync.call", side_effect=[{"task": task}, {}, {"task": task | {"reminders": []}}]) as call:
            sync_reminder(row, "mute")
            self.assertIn("--remove", call.call_args_list[1].args[0])


if __name__ == "__main__":
    unittest.main()
