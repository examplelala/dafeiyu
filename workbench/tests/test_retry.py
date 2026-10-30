"""Scan failures must not lose a whole day."""
import datetime as dt
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from reminder_core.contracts import ExecutionResult, task_request
from reminder_core.task_service import retry_delay


class RetryDelayTests(unittest.TestCase):
    def test_scan_retries_after_thirty_minutes_even_if_not_marked_retryable(self):
        task = {"attempts": 1, "max_attempts": 2, "action": "scan"}
        self.assertEqual(retry_delay(task, ExecutionResult(False, error="gateway down")),
                         dt.timedelta(minutes=30))

    def test_scan_stops_after_the_second_attempt(self):
        task = {"attempts": 2, "max_attempts": 2, "action": "scan"}
        self.assertIsNone(retry_delay(task, ExecutionResult(False, error="still down")))

    def test_query_only_retries_when_the_executor_says_so(self):
        task = {"attempts": 1, "max_attempts": 2, "action": "query"}
        self.assertIsNone(retry_delay(task, ExecutionResult(False, error="bad input")))
        self.assertEqual(retry_delay(task, ExecutionResult(False, retryable=True)),
                         dt.timedelta(minutes=1))

    def test_success_is_final(self):
        task = {"attempts": 1, "max_attempts": 2, "action": "scan"}
        self.assertIsNone(retry_delay(task, ExecutionResult(True)))

    def test_scan_gets_two_attempts_by_default(self):
        spec = task_request({"title": "检查", "action": "scan", "apply": True, "notify": False}, internal=True)
        self.assertEqual(spec["max_attempts"], 2)


if __name__ == "__main__":
    unittest.main()
