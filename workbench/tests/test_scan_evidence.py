"""Unsupported model proposals must not abort or bypass an inspection."""
import copy
import datetime as dt
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parents[2])]
from store import Store, TZ
from reminder_core.executors import ScanExecutor
from reminder_core.inputs.contracts import record
from reminder_core.inspection import result_summary
from reminder_core.repository import TaskRepository
from reminder_core.settings import DEFAULTS
from reminder_core.task_service import TaskService


AT = '2026-11-22T12:00:00+08:00'


def bundle():
    return {'evidence': [dict(evidence_id='user', purpose='evidence', actor='user',
        kind='message', event_at=AT, text='材料已经提交，明天去面试')],
        'reference': [dict(evidence_id='ledger', purpose='reference', actor='system',
        kind='document', text='原有台账仍 open')],
        'receipts': [dict(source_id='chat', ok=True, coverage_complete=True)]}


def candidate(item_id='valid', refs=None):
    return dict(item_id=item_id, title='准备面试', why_now='用户说了明天去面试', source='原始对话',
        notify_at=None, deadline=None, evidence_ids=refs if refs is not None else ['user'])


def update(quote='材料已经提交', **extra):
    return dict(item_id='submitted', status='completed', evidence=quote,
        observed_at=AT, evidence_ids=['user']) | extra


class ScanEvidenceTests(unittest.TestCase):
    def executor(self, plan, data=None):
        raw = json.dumps({'subtype': 'success', 'structured_output': plan})
        executor = ScanExecutor(planner=lambda *args: (plan, .01, raw))
        executor.inputs = Mock()
        executor.inputs.coordinator.collect.return_value = data or bundle()
        executor.inputs.delivery_checks.return_value = {'ok': True}
        return executor, raw

    def test_mixed_plan_keeps_supported_rows_and_blocks_alternate_delivery(self):
        plan = {'candidates': [candidate(), candidate('ledger-only', ['ledger'])],
            'state_updates': [update(), update('「材料已经提交」——用户完成了提交')],
            'followups': [{'kind': 'remind', 'title': '催办旧事项', 'at': AT}],
            'say': '台账没有反馈，赶快补交'}
        original = copy.deepcopy(plan)
        executor, raw = self.executor(plan)
        result = executor.execute({'config': DEFAULTS})
        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.payload['plan']['candidates'], [plan['candidates'][0]])
        self.assertEqual(result.payload['plan']['state_updates'], [plan['state_updates'][0]])
        self.assertEqual(len(result.payload['evidence_rejections']), 2)
        self.assertEqual(len(result.payload['withheld_actions']), 2)
        self.assertEqual(result.payload['plan']['followups'], [])
        self.assertEqual(result.payload['plan']['say'], '')
        self.assertEqual(result.raw_output, raw)
        self.assertEqual(result.cost_usd, .01)
        self.assertEqual(plan, original)

    def test_invalid_feedback_never_changes_state(self):
        for change in [dict(observed_at='2026-11-22T13:00:00+08:00'),
                dict(evidence='「材料已经提交」——用户已完成'), dict(evidence='明天已经面试完了'),
                dict(evidence_ids=['missing']), dict(evidence_ids=[]), dict(evidence=None)]:
            with self.subTest(change=change):
                clean, rejected, _ = ScanExecutor.filter_evidence(
                    {'candidates': [], 'state_updates': [update(**change)]}, bundle())
                self.assertEqual(clean['state_updates'], [])
                self.assertEqual(len(rejected), 1)
        for actor, kind, purpose in [('assistant', 'message', 'evidence'),
                ('system', 'message', 'evidence'), ('user', 'document', 'evidence'),
                ('user', 'message', 'reference')]:
            data = bundle()
            data['evidence'][0].update(actor=actor, kind=kind, purpose=purpose)
            clean, rejected, _ = ScanExecutor.filter_evidence(
                {'state_updates': [update()]}, data)
            self.assertEqual(clean['state_updates'], [])
            self.assertEqual(len(rejected), 1)

    def test_bad_candidate_does_not_hide_later_valid_candidate(self):
        plan = {'candidates': [None, candidate('unknown', ['missing']),
            candidate('ledger-only', ['ledger']), candidate()], 'state_updates': []}
        clean, rejected, _ = ScanExecutor.filter_evidence(plan, bundle())
        self.assertEqual(clean['candidates'], [candidate()])
        self.assertEqual(len(rejected), 3)

    def test_all_rejected_reports_rejections_instead_of_no_items(self):
        executor, _ = self.executor({'candidates': [candidate(refs=['ledger'])], 'state_updates': []})
        result = executor.execute({'config': DEFAULTS})
        self.assertTrue(result.ok)
        self.assertEqual(result.payload['plan']['candidates'], [])
        summary = result_summary({'candidates': [], 'created': [],
            'evidence_rejections': result.payload['evidence_rejections']})
        self.assertEqual(summary, '拦截 1 条证据不足的建议')

    def test_unexpected_failure_keeps_model_output_and_cost(self):
        executor, raw = self.executor({'candidates': [], 'state_updates': []})
        executor.inputs.delivery_checks.side_effect = RuntimeError('delivery unavailable')
        result = executor.execute({'config': DEFAULTS})
        self.assertFalse(result.ok)
        self.assertEqual(result.error, 'delivery unavailable')
        self.assertEqual(result.raw_output, raw)
        self.assertEqual(result.cost_usd, .01)

    def test_compaction_summary_is_reference_even_from_cached_user_message(self):
        source = {'id': 'chat', 'revision': 1, 'spec': {'purpose': 'evidence'}}
        text = ('This session is being continued from a previous conversation that ran out of context.\n'
                'Summary: 用户说材料已经提交')
        summary = record(source, 'cached', text, kind='message', role='user', event_at=AT)
        self.assertEqual((summary['actor'], summary['kind'], summary['purpose']),
            ('system', 'summary', 'reference'))
        summary['evidence_id'] = 'summary'
        clean, rejected, _ = ScanExecutor.filter_evidence(
            {'candidates': [candidate(refs=['summary'])],
             'state_updates': [update(evidence_ids=['summary'])]},
            {'evidence': [], 'reference': [summary]})
        self.assertEqual(clean['candidates'], [])
        self.assertEqual(clean['state_updates'], [])
        self.assertEqual(len(rejected), 2)
        original = record(source, 'real', '材料已经提交', kind='message', role='user', event_at=AT)
        self.assertEqual((original['actor'], original['kind'], original['purpose']), ('user', 'message', 'evidence'))

    def test_accepted_rows_are_applied_rejections_are_saved_without_retry(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder) / 'test.sqlite3')
            repo = TaskRepository(store)
            service = TaskService(repo)
            task = service.create({'title': '检查待办', 'action': 'scan', 'apply': True}, internal=True)
            claimed = repo.claim(dt.datetime.now(TZ), task['id'])
            params, precomputed = service.prepare(claimed)
            self.assertIsNone(precomputed)
            plan = {'candidates': [candidate(), candidate('invalid', ['ledger'])], 'state_updates': []}
            executor, raw = self.executor(plan)
            result = executor.execute(params)
            outcome = service.finish(claimed, params, result)
            self.assertEqual(outcome['status'], 'completed')
            with store.connect() as db:
                self.assertIsNotNone(db.execute("SELECT 1 FROM items WHERE item_id='valid'").fetchone())
                self.assertIsNone(db.execute("SELECT 1 FROM items WHERE item_id='invalid'").fetchone())
                run = dict(db.execute('SELECT * FROM runs WHERE id=?', (params['legacy_run_id'],)).fetchone())
                work = dict(db.execute('SELECT * FROM work_runs WHERE id=?', (claimed['run_id'],)).fetchone())
                self.assertEqual(db.execute('SELECT count(*) FROM reminders').fetchone()[0], 0)
            self.assertEqual(run['status'], 'completed')
            self.assertEqual(len(json.loads(run['result'])['evidence_rejections']), 1)
            self.assertEqual(run['raw_output'], raw)
            self.assertEqual(work['raw_output'], raw)
            self.assertEqual(repo.get(task['id'])['status'], 'completed')


if __name__ == '__main__':
    unittest.main()
