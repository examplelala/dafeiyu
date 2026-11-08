"""Offline acceptance of executor -> judge -> user answer -> next instruction."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parents[2])]
from store import Store
from reminder_core.autocontinue import AutoContinue, run_loop, turn_prompt
from reminder_core.agent_judge import JudgeController, review_snapshot, invoke_judge
from reminder_core.execution.events import Recorder
from reminder_core.execution.service import ExecutionService
from reminder_core.repository import TaskRepository
from reminder_core.task_service import TaskService
from reminder_core.notifier import NotificationDispatcher
from reminder_core.contracts import Receipt
from app.application import Application
from core.channels.feishu_cards import build_card
from core.contracts import InvocationContext


def decision(action='continue', **fields):
    return {'decision': action, 'summary': '需要验证实际产物。',
            'next_prompt': '读取 result.txt，验证结果并报告证据。' if action == 'continue' else '',
            'question': '选择保留现有格式还是改为新格式？' if action == 'ask_user' else '',
            'options': ['保留现有格式', '改为新格式'] if action == 'ask_user' else [],
            'recommendation': '建议先保留现有格式。' if action == 'ask_user' else '',
            'evidence': [], **fields}


class JudgeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.work = self.root/'workspace'
        self.work.mkdir()
        self.store = Store(self.root/'state.sqlite3')
        self.manager = AutoContinue(self.store)
        self.repo = TaskRepository(self.store)
        self.launch = Mock()
        self.app = Application(self.store, self.repo, TaskService(self.repo), self.manager,
                               ExecutionService(self.store), launch_auto=self.launch)
        self.addCleanup(self.app.close)

    def task(self, **fields):
        return self.manager.create({'title': '交付报告', 'prompt': '完成报告并验证，不修改任务范围',
                                    'cwd': str(self.work), 'max_rounds': 5, **fields})

    def loop(self, task, execute, judge):
        real_finish = self.manager.finish_turn
        def finish(*args, **kwargs):
            real_finish(*args, **kwargs)
            self.manager.update(task['id'], next_at=None)
        with patch.object(self.manager, 'finish_turn', side_effect=finish):
            run_loop(self.manager, task['id'], execute, lambda snap, current, store: (judge(snap, current), {'model': 'independent-model', 'cost_usd': .01}))

    def finished(self, **fields):
        task = self.task(**fields)
        self.manager.start(task['id'])
        turn = self.manager.begin_turn(task['id'])
        self.manager.finish_turn(task['id'], turn, result='报告已完成。')
        return self.manager.get(task['id'])

    def ask(self, task):
        controller = JudgeController(self.manager, lambda *a: (decision('ask_user'), {}))
        controller.review(task['id'])
        current = self.manager.get(task['id'])
        return current, {'root_id': 'om_question', 'card_type': 'judge', 'task_id': task['id'],
                         'run_id': 'auto:' + current['judge_last_turn'], 'judge_question_id': current['judge_question_id']}

    def test_judge_reads_actual_artifact_and_writes_the_executors_next_input(self):
        task = self.task()
        self.manager.start(task['id'])
        prompts, snapshots = [], []
        def execute(manager, current, turn):
            prompts.append(turn_prompt(current))
            (self.work/'result.txt').write_text('待验证' if current['rounds'] == 1 else '验证完成，报告正文', encoding='utf-8')
            Recorder(self.store, 'auto:' + turn).emit('Write', data={'artifact_path': str(self.work/'result.txt')})
            return {'result': '全部完成'}
        def judge(snapshot, current):
            snapshots.append(snapshot)
            if len(snapshots) == 1:
                self.assertEqual(snapshot['artifacts'][0]['text'], '待验证')
                return decision(next_prompt='先核对报告原始依据，修复遗漏，再验证并交付。')
            self.assertIn('验证完成', snapshot['artifacts'][0]['text'])
            return decision('complete', summary='报告与验证证据均已交付。', evidence=['file:result.txt'])
        self.loop(task, execute, judge)
        self.assertEqual(len(prompts), 2)
        self.assertIn('先核对报告原始依据', prompts[1])
        self.assertIn(task['prompt'], prompts[1])
        self.assertNotIn('固定轮次执行规则', prompts[1])
        current = self.manager.get(task['id'])
        self.assertEqual((current['rounds'], current['finish_reason']), (2, 'goal_completed'))
        self.assertEqual(len(self.manager.detail(task['id'])['reviews']), 2)
        with self.store.connect() as db:
            verification = db.execute('SELECT actor,source FROM runtime_verifications').fetchone()
            self.assertEqual(tuple(verification), ('agent-judge', 'agent-judge'))

    def test_question_waits_and_card_answer_is_rejudged_before_the_next_execution(self):
        task = self.finished()
        current, route = self.ask(task)
        self.assertEqual(current['status'], 'waiting_user')
        self.assertIsNone(self.manager.begin_turn(task['id']))
        with self.assertRaisesRegex(ValueError, '等待回答'):
            self.manager.start(task['id'])
        self.app.conversations.record(InvocationContext('fish', request_id='daily', conversation_id='fish:owner'), 'user', '日常秘密')
        model = Mock(side_effect=AssertionError('answer must go to the judge'))
        reply = self.app.card_chat(route, '选 B，但只修改格式', 'om_answer', model)
        self.assertIn('交给评判者', reply['content'][0]['text'])
        self.assertEqual(self.manager.get(task['id'])['rounds'], 1)
        self.assertEqual(self.manager.get(task['id'])['max_rounds'], 5)
        self.launch.assert_called_once()
        calls = []
        def judge(snapshot, current):
            calls.append('judge')
            self.assertNotIn('日常秘密', json.dumps(snapshot, ensure_ascii=False))
            if len(calls) == 1:
                self.assertEqual(snapshot['answers'][0]['answer'], '选 B，但只修改格式')
                return decision(next_prompt='按用户选择 B 修改格式，保留正文内容。')
            return decision('complete', evidence=['turn:' + current['judge_last_turn']])
        def execute(manager, current, turn):
            self.assertEqual(calls, ['judge'])
            self.assertIn('按用户选择 B 修改格式', turn_prompt(current))
            return {'result': '已交付格式修改后的报告正文。'}
        self.loop(task, execute, judge)
        self.assertEqual(self.manager.get(task['id'])['finish_reason'], 'goal_completed')
        self.assertEqual(self.app.conversations.messages('fish:owner')[0]['content'], '日常秘密')

    def test_old_question_reply_cannot_answer_a_new_question_or_restart_it(self):
        task = self.finished()
        _, old = self.ask(task)
        self.app.card_chat(old, '选 A', 'om_answer1', Mock())
        JudgeController(self.manager, lambda *a: (decision('ask_user', question='现在需要选择交付范围。'), {})).review(task['id'])
        pending = self.manager.get(task['id'])['judge_question_id']
        self.assertNotEqual(pending, old['judge_question_id'])
        reply = self.app.card_chat(old, '补充旧问题', 'om_late', Mock())
        self.assertIn('不会重新启动', reply['content'][0]['text'])
        self.assertEqual(self.manager.get(task['id'])['judge_question_id'], pending)
        self.assertEqual(self.manager.get(task['id'])['status'], 'waiting_user')
        snapshot = review_snapshot(self.manager, self.manager.get(task['id']))
        self.assertEqual(snapshot['latest_user_feedback'][-1]['refs']['judge_question_id'], old['judge_question_id'])

    def test_manual_pause_stays_authoritative_when_an_answer_arrives(self):
        task = self.finished()
        _, route = self.ask(task)
        self.manager.stop(task['id'])
        reply = self.app.card_chat(route, '选 B', 'om_pausedanswer', Mock())
        self.assertIn('手动暂停', reply['content'][0]['text'])
        self.assertEqual(self.manager.get(task['id'])['status'], 'paused')
        self.launch.assert_not_called()
        self.manager.start(task['id'])
        self.assertEqual(self.manager.get(task['id'])['judge_state'], 'pending')
        self.assertEqual(self.manager.get(task['id'])['max_rounds'], 5)

    def test_stop_during_review_discards_the_late_instruction(self):
        task = self.finished()
        def judge(*args):
            self.manager.stop(task['id'])
            return decision(), {}
        JudgeController(self.manager, judge).review(task['id'])
        current = self.manager.get(task['id'])
        self.assertEqual(current['status'], 'paused')
        self.assertEqual(current['judge_next_prompt'], '')
        self.assertEqual(self.manager.detail(task['id'])['reviews'][0]['state'], 'superseded')

    def test_new_user_requirements_during_review_invalidate_an_old_completion(self):
        task = self.finished()
        def judge(*args):
            context = InvocationContext('feishu-card', request_id='new-requirement', conversation_id='fish:task:' + task['id'])
            self.app.conversations.record(context, 'user', '还需要补充验证结果，先不要结束。')
            return decision('complete', evidence=['turn:' + task['judge_last_turn']]), {}
        JudgeController(self.manager, judge).review(task['id'])
        current = self.manager.get(task['id'])
        self.assertEqual((current['status'], current['judge_state']), ('running', 'pending'))
        self.assertNotEqual(current['finish_reason'], 'goal_completed')
        self.assertEqual(self.manager.detail(task['id'])['reviews'][0]['state'], 'superseded')

    def test_last_round_continue_stops_without_claiming_goal_completion(self):
        task = self.finished(max_rounds=1)
        JudgeController(self.manager, lambda *a: (decision(), {})).review(task['id'])
        current = self.manager.get(task['id'])
        self.assertEqual((current['status'], current['finish_reason']), ('completed', 'round_limit'))
        self.assertIsNone(self.manager.begin_turn(task['id']))
        self.assertEqual(self.manager.detail(task['id'])['questions'], [])
        with self.store.connect() as db:
            self.assertNotEqual(db.execute('SELECT verification FROM runtime_runs WHERE id=?', ('auto:' + current['judge_last_turn'],)).fetchone()[0], 'accepted')

    def test_last_round_question_is_delivered_and_answer_cannot_create_extra_execution(self):
        task = self.finished(max_rounds=1)
        current, route = self.ask(task)
        self.assertEqual((current['status'], current['finish_reason']), ('waiting_user', 'round_limit'))
        self.assertIsNone(self.manager.begin_turn(task['id']))
        sender = Mock()
        sender.resolve_self.return_value = 'oc_test'
        sender.send.return_value = Receipt('om_last_question', 'oc_test')
        dispatcher = NotificationDispatcher(self.repo, sender, quiet=lambda: False)
        dispatcher.flush()
        dispatcher.flush()
        sender.send.assert_called_once()
        notification = sender.send.call_args.args[0]
        self.assertTrue(notification.metadata['rounds_exhausted'])
        self.assertEqual(notification.metadata['judge_question_id'], route['judge_question_id'])
        card = json.dumps(build_card(notification.text, notification.metadata), ensure_ascii=False)
        self.assertIn('轮次用完·等你决策', card)
        self.assertIn('A. 保留现有格式', card)
        self.assertIn('建议先保留现有格式', card)
        detail = self.manager.detail(task['id'])
        self.assertEqual(detail['questions'][0]['feishu_delivery']['status'], 'sent')
        reply = self.app.card_chat(route, '选 A', 'om_final_answer', Mock())
        self.assertIn('不会再启动执行', reply['content'][0]['text'])
        self.assertEqual(reply['answer']['rounds_remaining'], 0)
        self.assertEqual(self.manager.get(task['id'])['max_rounds'], 1)
        self.loop(task, Mock(side_effect=AssertionError('budget exhausted')),
                  lambda snap, current: decision(next_prompt='保留回答，等待明确追加轮数。'))
        self.assertEqual(self.manager.get(task['id'])['status'], 'completed')
        duplicate = self.app.card_chat(route, '选 A', 'om_final_answer', Mock())
        self.assertTrue(duplicate['answer']['duplicate'])
        self.assertEqual(self.manager.get(task['id'])['rounds'], 1)

    def test_explicit_new_batch_after_final_answer_keeps_session_and_adds_only_authorized_rounds(self):
        task = self.finished(max_rounds=1)
        _, route = self.ask(task)
        self.app.card_chat(route, '先保留证据', 'om_keep', Mock())
        self.loop(task, Mock(side_effect=AssertionError('budget exhausted')), lambda *a: decision())
        resumed = self.manager.start(task['id'], rounds=2)
        self.assertEqual((resumed['batch_start_round'], resumed['max_rounds']), (1, 3))
        self.assertEqual(resumed['session_id'], task['session_id'])

    def test_task_specific_judge_context_is_pinned_within_evidence_budget(self):
        brief = self.work/'research-brief.md'
        brief.write_text('场景→问题→机制→方法→证据', encoding='utf-8')
        task = self.finished(judge_prompt='主动重建研究链路，提出可反驳见解。', judge_context_paths=['research-brief.md'])
        for i in range(12):
            artifact = self.work/('noise' + str(i) + '.txt')
            artifact.write_text('噪声' * 5000, encoding='utf-8')
            Recorder(self.store, 'auto:' + task['judge_last_turn']).emit('Write', data={'artifact_path': str(artifact)})
        snapshot = review_snapshot(self.manager, task)
        self.assertEqual(snapshot['artifacts'][0]['path'], 'research-brief.md')
        self.assertIn('file:research-brief.md', snapshot['available_evidence'])
        self.assertLessEqual(sum(len(a['text'].encode('utf-8')) for a in snapshot['artifacts']), 28000)
        with patch('reminder_core.model_adapter.invoke_model', return_value=json.dumps({'structured_output': decision()})) as model:
            invoke_judge(snapshot, task, self.store)
        self.assertIn(task['judge_prompt'], model.call_args.args[0])

    def test_task_revision_preserves_budget_session_and_validates_context_paths(self):
        task = self.task()
        revised = self.manager.configure(task['id'], {'prompt': '对齐研究问题与方法', 'judge_prompt': '提出独立见解', 'judge_context_paths': ['brief.md']})
        self.assertEqual((revised['rounds'], revised['max_rounds'], revised['session_id']), (0, 5, task['session_id']))
        for paths in (['../outside.md'], ['.env'], ['.git/config'], ['.'], ['a.md']*4, 'a.md'):
            with self.assertRaises(ValueError):
                self.manager.configure(task['id'], {'judge_context_paths': paths})
        self.manager.start(task['id'])
        with self.assertRaisesRegex(ValueError, '停止任务'):
            self.manager.configure(task['id'], {'prompt': '不能在运行中修改'})
        pending_task = self.finished()
        self.ask(pending_task)
        self.manager.stop(pending_task['id'])
        with self.assertRaisesRegex(ValueError, '处理待答问题'):
            self.manager.configure(pending_task['id'], {'prompt': '不能绕过暂停中的待答问题'})

    def test_revised_completed_task_is_rejudged_under_new_goal_before_execution(self):
        task = self.finished(max_rounds=1)
        JudgeController(self.manager, lambda *a: (decision(), {})).review(task['id'])
        self.manager.configure(task['id'], {'prompt': '重建研究链路', 'judge_prompt': '主动提出机制解释'})
        self.manager.start(task['id'], rounds=1)
        self.assertIsNone(self.manager.begin_turn(task['id']))
        seen = []
        def judge(snapshot, current):
            seen.append(snapshot['task']['prompt'])
            if len(seen) == 1:
                return decision(next_prompt='先识别研究链路断点，再核对一项原始证据。')
            return decision('complete', evidence=['turn:' + current['judge_last_turn']])
        def execute(manager, current, turn):
            self.assertEqual(seen, ['重建研究链路'])
            self.assertIn('先识别研究链路断点', turn_prompt(current))
            return {'result': '研究断点和原始证据已交付'}
        self.loop(task, execute, judge)
        self.assertEqual(self.manager.get(task['id'])['rounds'], 2)

    def test_invalid_review_pauses_and_retry_reviews_before_executing(self):
        task = self.finished()
        JudgeController(self.manager, lambda *a: (decision(next_prompt=''), {})).review(task['id'])
        current = self.manager.get(task['id'])
        self.assertEqual((current['status'], current['finish_reason']), ('paused', 'judge_error'))
        self.manager.start(task['id'])
        self.assertEqual(self.manager.get(task['id'])['rounds'], 1)
        self.loop(task, Mock(side_effect=AssertionError('must review before execution')),
                  lambda snap, current: decision('complete', evidence=['turn:' + current['judge_last_turn']]))
        self.assertEqual(self.manager.get(task['id'])['finish_reason'], 'goal_completed')

    def test_new_batch_after_review_failure_cannot_skip_the_pending_review(self):
        task = self.finished(max_rounds=1)
        JudgeController(self.manager, lambda *a: (decision(next_prompt=''), {})).review(task['id'])
        current = self.manager.start(task['id'], rounds=2)
        self.assertEqual((current['max_rounds'], current['judge_state']), (3, 'pending'))
        self.assertIsNone(self.manager.begin_turn(task['id']))

    def test_cancelled_executor_is_reviewed_only_after_explicit_resume(self):
        task = self.task()
        self.manager.start(task['id'])
        turn = self.manager.begin_turn(task['id'])
        self.manager.stop(task['id'])
        self.manager.finish_turn(task['id'], turn, cancelled=True)
        current = self.manager.get(task['id'])
        self.assertEqual((current['status'], current['judge_state']), ('paused', 'pending'))
        self.manager.start(task['id'])
        self.assertEqual(self.manager.get(task['id'])['judge_last_turn'], turn)

    def test_committed_executor_result_survives_restart_without_reexecution(self):
        task = self.finished()
        self.manager = AutoContinue(Store(self.store.path))
        self.loop(task, Mock(side_effect=AssertionError('duplicate executor round')),
                  lambda snap, current: decision('complete', evidence=['turn:' + current['judge_last_turn']]))
        self.assertEqual(self.manager.get(task['id'])['rounds'], 1)

    def test_interrupted_executor_is_reviewed_before_any_new_round(self):
        task = self.task(max_rounds=1)
        self.manager.start(task['id'])
        turn = self.manager.begin_turn(task['id'])
        seen = []
        def judge(snapshot, current):
            seen.append(snapshot['turn']['status'])
            return decision()
        self.loop(task, Mock(side_effect=AssertionError('must not start round two')), judge)
        self.assertEqual(seen, ['interrupted'])
        self.assertEqual(self.manager.get(task['id'])['finish_reason'], 'round_limit')

    def test_recovered_review_uses_one_persisted_decision(self):
        task = self.finished()
        def crash(*args):
            raise SystemExit('simulated controller crash')
        with self.assertRaises(SystemExit):
            JudgeController(self.manager, crash).review(task['id'])
        self.assertEqual(self.manager.get(task['id'])['judge_state'], 'reviewing')
        judge = Mock(return_value=(decision('complete', evidence=['turn:' + task['judge_last_turn']]), {}))
        JudgeController(self.manager, judge).review(task['id'])
        JudgeController(self.manager, judge).review(task['id'])
        self.assertEqual(judge.call_count, 1)
        self.assertEqual(len(self.manager.detail(task['id'])['reviews']), 1)
        with self.store.connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM runtime_verifications').fetchone()[0], 1)

    def test_snapshot_reads_only_bounded_evidence_in_the_task_directory_and_keeps_goal(self):
        task = self.task(prompt='前半目标' * 2200 + '必须保留末尾要求')
        self.manager.start(task['id'])
        turn = self.manager.begin_turn(task['id'])
        (self.work/'result.txt').write_text('实际产物', encoding='utf-8')
        (self.work/'manager.key').write_text('private-key-content')
        outside = self.root/'outside.txt'; outside.write_text('outside-private')
        trace = Recorder(self.store, 'auto:' + turn)
        for path in (self.work/'result.txt', self.work/'manager.key', outside):
            trace.emit('Write', data={'artifact_path': str(path)})
        self.manager.finish_turn(task['id'], turn, result='`result.txt` 全部完成')
        snapshot = review_snapshot(self.manager, self.manager.get(task['id']))
        self.assertEqual(snapshot['task']['prompt'], task['prompt'])
        self.assertEqual([a['path'] for a in snapshot['artifacts']], ['result.txt'])
        self.assertNotIn('private-key-content', json.dumps(snapshot))
        self.assertNotIn('outside-private', json.dumps(snapshot))

    def test_fabricated_evidence_cannot_mark_a_goal_complete(self):
        task = self.finished()
        JudgeController(self.manager, lambda *a: (decision('complete', evidence=['file:imaginary.txt']), {})).review(task['id'])
        self.assertEqual(self.manager.get(task['id'])['finish_reason'], 'judge_error')

    def test_judge_uses_its_own_model_budget_and_no_executor_session(self):
        task = self.finished(judge_model='review:independent', judge_budget_usd=.25)
        envelope = {'subtype': 'success', 'structured_output': decision(), 'model_used': 'review:independent', 'total_cost_usd': .02}
        with patch('reminder_core.model_adapter.invoke_model', return_value=json.dumps(envelope)) as model:
            _, metadata = invoke_judge(review_snapshot(self.manager, task), task, self.store)
        prompt, schema, config = model.call_args.args
        self.assertEqual(config['model'], 'review:independent')
        self.assertEqual(config['budget_usd'], .25)
        self.assertNotIn(task['session_id'], prompt)
        self.assertIn('亲自组织执行者下一轮收到的完整指令', prompt)
        self.assertEqual(schema['properties']['evidence']['items']['enum'], review_snapshot(self.manager, task)['available_evidence'])
        self.assertEqual(metadata['cost_usd'], .02)

    def test_question_notification_preserves_id_choices_and_waiting_state(self):
        task = self.finished()
        _, route = self.ask(task)
        seen = []
        class Sender:
            def resolve_self(inner): return 'oc_test'
            def send(inner, notification):
                seen.append(notification)
                return Receipt('om_test', 'oc_test')
        NotificationDispatcher(self.repo, Sender(), quiet=lambda: False).flush()
        self.assertEqual(len(seen), 1)
        metadata = seen[0].metadata
        self.assertEqual(metadata['judge_question_id'], route['judge_question_id'])
        self.assertEqual(metadata['status'], 'waiting_user')
        card = build_card(seen[0].text, metadata)
        body = json.dumps(card, ensure_ascii=False)
        self.assertIn('等你回答', body)
        self.assertIn('A. 保留现有格式', body)
        self.assertNotIn('输入框', body)

    def test_an_answer_cannot_be_redirected_to_another_task(self):
        task = self.finished()
        _, route = self.ask(task)
        other = self.task()
        with self.assertRaisesRegex(ValueError, '关联的问题'):
            self.app.answer_judge(other['id'], route['judge_question_id'], 'B', 'om_wrong')
        self.assertEqual(self.app.conversations.messages('fish:task:' + other['id']), [])

    def test_answered_question_is_not_later_sent_as_a_new_pending_notification(self):
        task = self.finished()
        _, route = self.ask(task)
        self.app.card_chat(route, 'A', 'om_answer_before_send', Mock())
        sender = Mock()
        sender.resolve_self.return_value = 'oc_test'
        NotificationDispatcher(self.repo, sender, quiet=lambda: False).flush()
        sender.send.assert_not_called()

    def test_schema_upgrade_preserves_legacy_task_without_starting_it(self):
        from reminder_core.agent_judge import COLUMNS
        task = self.task(judge_enabled=False)
        with self.store.connect() as db:
            sql = db.execute("SELECT sql FROM sqlite_master WHERE name='auto_tasks'").fetchone()[0]
        for key, declaration in COLUMNS.items():
            sql = sql.replace(', ' + key + ' ' + declaration, '')
        self.assertNotIn('judge_enabled', sql)
        legacy = Store(self.root/'legacy.sqlite3')
        with legacy.connect() as db:
            db.execute(sql)
            columns = [r[1] for r in db.execute('PRAGMA table_info(auto_tasks)')]
            db.execute('INSERT INTO auto_tasks (' + ','.join(columns) + ') VALUES (' + ','.join('?' for _ in columns) + ')', [task[k] for k in columns])
        restored = AutoContinue(legacy).get(task['id'])
        self.assertEqual(restored['prompt'], task['prompt'])
        self.assertEqual(restored['session_id'], task['session_id'])
        self.assertEqual((restored['status'], restored['rounds']), ('paused', 0))
        self.assertTrue(restored['judge_enabled'])

    def test_new_tasks_default_to_judging_and_validate_configuration(self):
        self.assertTrue(self.task()['judge_enabled'])
        for fields in ({'judge_enabled': 'yes'}, {'judge_budget_usd': 0}, {'judge_budget_usd': float('nan')}, {'judge_model': 'bad model'}, {'judge_model': False}):
            with self.assertRaises(ValueError): self.task(**fields)


if __name__ == '__main__':
    unittest.main()
