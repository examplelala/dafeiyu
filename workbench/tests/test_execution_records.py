import datetime as dt
import http.client
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from store import Store, TZ
from reminder_core.repository import TaskRepository
from reminder_core.task_service import TaskService
from reminder_core.worker import Worker
from reminder_core.executors import ExecutorRegistry, QueryExecutor
from reminder_core.autocontinue import AutoContinue, execute_with_fallback
from reminder_core.execution.events import Recorder, CliEvidence
from reminder_core.execution.service import ExecutionService
from reminder_core.contracts import ExecutionResult
from serve import Console

STAMP = dt.datetime(2026, 10, 31, 12, tzinfo=TZ)


def tools(path='report.md', error=False):
    return [
        {'type': 'assistant', 'message': {'content': [
            {'type': 'thinking', 'thinking': 'private reasoning must not appear'},
            {'type': 'tool_use', 'id': 'write-1', 'name': 'Write', 'input': {'file_path': path, 'content': 'test'}}]}},
        {'type': 'user', 'message': {'content': [{'type': 'tool_result', 'tool_use_id': 'write-1',
            'content': 'saved API_KEY=do-not-display', 'is_error': error}]}}
    ]


class TestExecutionRecords(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.store = Store(self.base / 'test.sqlite3')
        self.repo = TaskRepository(self.store)
        self.service = TaskService(self.repo, lambda: STAMP)
        self.auto = AutoContinue(self.store)
        self.records = ExecutionService(self.store)

    def work(self, **kwargs):
        return self.service.create({'title': '查询公告', 'action': 'query', 'question': '是否发布？',
                                    'sources': ['https://example.com/notices'], **kwargs})

    def auto_run(self):
        task = self.auto.create({'title': '生成报告', 'prompt': '生成并验证报告', 'cwd': str(self.base), 'max_rounds': 1})
        self.auto.start(task['id'])
        return task, self.auto.begin_turn(task['id'])

    def test_real_worker_stages_and_notifications_have_independent_status(self):
        task = self.work()
        class Fetcher:
            def fetch(self, url):
                return dict(url=url, final_url=url, fetched_at=STAMP.isoformat(), text='公告已发布')
        envelope = {'subtype': 'success', 'structured_output': {'status': 'found', 'summary': '公告已发布'}, 'total_cost_usd': .02}
        executor = QueryExecutor(fetcher=Fetcher(), model=lambda *args: json.dumps(envelope))
        Worker(self.repo, self.service, ExecutorRegistry({'query': executor})).run_ready()
        record = self.records.detail(self.records.list()['records'][0]['id'])
        self.assertEqual(record['status'], 'completed')
        self.assertEqual(record['definition_id'], 'task:' + task['id'])
        self.assertEqual([s['title'] for s in record['steps']], ['准备执行上下文', '执行任务', '读取公开来源', '分析来源内容', '保存结果'])
        self.assertTrue(all(s['status'] == 'completed' for s in record['steps']))
        self.assertEqual(record['notifications'][0]['status'], 'pending')
        with self.store.connect() as db:
            db.execute("UPDATE work_notifications SET status='failed',error='network'")
        self.assertEqual(self.records.detail(record['id'])['status'], 'completed')
        self.assertEqual(self.repo.get(task['id'])['attempts'], 1)

    def test_delayed_start_displays_the_original_time_and_actual_delay(self):
        task=self.work(notify=False)
        delayed=STAMP+dt.timedelta(hours=3,minutes=11)
        claimed=self.repo.claim(delayed,task['id'])
        self.repo.finish(claimed,ExecutionResult(True,{'summary':'fixture'}),'completed',stamp=delayed)
        record=self.records.detail('work:'+claimed['run_id'])
        self.assertEqual(record['requested_for'],STAMP.isoformat(timespec='seconds'))
        self.assertEqual(record['start_delay_seconds'],11460)

    def test_closed_mcd_history_and_skipped_tasks_have_truthful_read_labels(self):
        task=self.service.create({'title':'牛肉套餐','action':'mcd','notify':False},internal=True)
        claimed=self.repo.claim(STAMP,task['id'])
        result={'stores':[{'storeCode':'one','open':False}], 'successful_stores':[],
                'deals':[],'errors':[],'config':{'radius_m':1500,'threshold':24},'summary':'old misleading summary'}
        # Seed a historical record as it was stored before the wording correction.
        with self.store.connect() as db:
            db.execute("UPDATE work_runs SET result=?,status='completed',finished_at=? WHERE id=?",(json.dumps(result),STAMP.isoformat(),claimed['run_id']))
            db.execute("UPDATE work_tasks SET status='completed' WHERE id=?",(task['id'],))
        record=self.records.detail('work:'+claimed['run_id'])
        self.assertEqual(record['outcome_label'],'门店未营业')
        self.assertIn('未查询菜单或核价',record['summary'])
        self.assertEqual(record['result']['summary'],record['summary'])
        with self.store.connect() as db:
            self.assertEqual(json.loads(db.execute('SELECT result FROM work_runs WHERE id=?',(claimed['run_id'],)).fetchone()[0])['summary'],'old misleading summary')
        task=self.work(notify=False);claimed=self.repo.claim(STAMP,task['id'])
        self.repo.finish(claimed,ExecutionResult(True,{'status':'skipped','summary':'fixture'}),'completed',stamp=STAMP)
        record=self.records.detail('work:'+claimed['run_id'])
        self.assertEqual(record['outcome_label'],'已跳过');self.assertEqual(record['status'],'completed')

    def test_prepare_failure_does_not_invent_execution(self):
        self.work(max_attempts=1)
        with patch.object(self.service, 'prepare', side_effect=ValueError('bad context')):
            Worker(self.repo, self.service).run_ready()
        record = self.records.detail(self.records.list()['records'][0]['id'])
        self.assertEqual(record['status'], 'failed')
        self.assertEqual([s['id'] for s in record['steps']], ['prepare', 'commit'])
        self.assertEqual(record['steps'][0]['status'], 'failed')

    def test_source_failure_is_visible_and_retry_has_distinct_records(self):
        self.work(max_attempts=2)
        class Fetcher:
            def fetch(self, url):
                raise TimeoutError('source timeout')
        worker = Worker(self.repo, self.service, ExecutorRegistry({'query': QueryExecutor(fetcher=Fetcher())}))
        worker.run_ready()
        with self.store.connect() as db:
            db.execute("UPDATE work_tasks SET status='ready'")
        worker.run_ready()
        records = self.records.list()['records']
        self.assertEqual(len(records), 2)
        self.assertEqual(self.records.list(status='issues')['total'], 2)
        self.assertNotEqual(records[0]['id'], records[1]['id'])
        for record in records:
            steps = self.records.detail(record['id'])['steps']
            self.assertEqual(next(s for s in steps if s['title'] == '读取公开来源')['status'], 'failed')
            self.assertNotIn('分析来源内容', [s['title'] for s in steps])

    def test_precomputed_expiry_does_not_claim_backend_ran(self):
        task = self.work()
        self.service.clock = lambda: STAMP + dt.timedelta(days=10)
        with patch('reminder_core.worker.ExecutorRegistry.execute') as execute:
            Worker(self.repo, self.service, clock=lambda: STAMP).run_ready()
            execute.assert_not_called()
        record = self.records.detail(self.records.list()['records'][0]['id'])
        self.assertNotIn('执行任务', [s['title'] for s in record['steps']])
        self.assertEqual(record['status'], 'expired')

    def test_fallback_attempts_keep_the_original_persisted_round(self):
        task, turn = self.auto_run()
        calls = []
        def execute(manager, current, log_id):
            calls.append(current['_run_id'])
            Recorder(manager.store, 'auto:' + current['_run_id']).emit('尝试模型', step_id=log_id)
            return {'error': '503 service unavailable'} if len(calls) == 1 else {'result': 'done'}
        execute_with_fallback(self.auto, self.auto.get(task['id']), turn, execute)
        self.assertEqual(calls, [turn, turn])
        self.assertEqual(len(self.records.detail('auto:' + turn)['steps']), 2)

    def test_recording_failure_does_not_change_execution_outcome(self):
        task = self.work()
        class Executor:
            def execute(self, action, params):
                return ExecutionResult(True, {'summary': 'done'})
        # Simulate a missing evidence table while business tables remain usable.
        with self.store.connect() as db:
            db.execute('DROP TABLE execution_events')
        with self.assertLogs('reminder_core.execution.events', level='ERROR'):
            result = Worker(self.repo, self.service, Executor()).run_ready()
        self.assertEqual(result[0]['status'], 'completed')
        self.assertEqual(self.repo.get(task['id'])['status'], 'completed')

    def test_cli_evidence_deduplicates_hides_secrets_and_downloads_only_registered_artifacts(self):
        task, turn = self.auto_run()
        (self.base / 'report.md').write_text('report', encoding='utf-8')
        parser = CliEvidence(Recorder(self.store, 'auto:' + turn).emit, turn)
        for event in tools() * 2:
            parser.consume(event)
        record = self.records.detail('auto:' + turn)
        self.assertEqual(len(record['steps']), 1)
        self.assertEqual(record['steps'][0]['status'], 'completed')
        rendered = json.dumps(record)
        self.assertNotIn('private reasoning', rendered)
        self.assertNotIn('do-not-display', rendered)
        self.assertEqual(len(record['artifacts']), 1)
        artifact = record['artifacts'][0]
        self.assertEqual(self.records.artifact(record['id'], artifact['id']), ('report.md', b'report'))
        self.assertIsNone(self.records.artifact(record['id'], 'report.md'))
        self.assertIsNone(self.records.artifact(record['id'], '../test.sqlite3'))

    def test_failed_file_tool_and_sensitive_or_outside_paths_are_not_artifacts(self):
        _, turn = self.auto_run()
        for i, (path, error) in enumerate([('report.md', True), ('../outside.md', False), ('.env', False), ('.ENV', False), ('.git/config', False)]):
            parser = CliEvidence(Recorder(self.store, 'auto:' + turn).emit, str(i))
            for event in tools(path, error):
                parser.consume(event)
        self.assertEqual(self.records.detail('auto:' + turn)['artifacts'], [])

    def test_symlink_outside_the_task_directory_is_not_an_artifact(self):
        outside = self.base.parent / 'outside-execution.txt'
        link = self.base / 'link.txt'
        try:
            link.symlink_to(outside)
        except OSError as exc:
            if getattr(exc, 'winerror', None) == 1314:
                self.skipTest('Windows account cannot create symlinks')
            raise
        self.assertIsNone(self.records._artifact_path(str(self.base), str(link)))

    def test_legacy_jsonl_is_read_without_writing_or_fabricating_timestamps(self):
        task, turn = self.auto_run()
        log = self.auto.state_dir(task['id']) / (turn + '.jsonl')
        log.write_text('\n'.join(json.dumps(e) for e in tools()) + '\nnot json\n', encoding='utf-8')
        # Simulate a round completed by an older application version.
        with self.store.connect() as db:
            db.execute("UPDATE auto_turns SET status='completed',finished_at=?,log_path=? WHERE id=?", (STAMP.isoformat(), str(log), turn))
        record = self.records.detail('auto:' + turn)
        self.assertEqual(record['coverage'], 'cli_log')
        self.assertEqual(record['outcome_label'], '本轮已结束')
        self.assertIsNone(record['steps'][0]['started_at'])
        self.assertIsNone(record['steps'][0]['duration_seconds'])
        with self.store.connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM execution_events').fetchone()[0], 0)
        with self.store.connect() as db:
            db.execute('UPDATE auto_turns SET log_path=? WHERE id=?', (str(self.base / 'other.jsonl'), turn))
        blocked = self.records.detail('auto:' + turn)
        self.assertEqual(blocked['coverage'], 'summary')
        self.assertTrue(blocked['warnings'])

    def test_summary_only_history_does_not_claim_steps_and_open_steps_remain_incomplete(self):
        task = self.work()
        claimed = self.repo.claim(STAMP)
        self.repo.finish(claimed, ExecutionResult(True, {'summary': 'done'}), 'completed', stamp=STAMP)
        key = 'work:' + claimed['run_id']
        record = self.records.detail(key)
        self.assertEqual(record['coverage'], 'summary')
        self.assertEqual([s['title'] for s in record['steps']], ['历史执行摘要'])
        Recorder(self.store, key).emit('unclosed', 'running', step_id='open')
        self.assertEqual(self.records.detail(key)['steps'][0]['status'], 'incomplete')
        self.repo.delete_task(task['id'])
        with self.store.connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM execution_events').fetchone()[0], 0)

    def test_listing_filters_and_complete_counts_with_both_backends(self):
        self.work()
        claimed = self.repo.claim(STAMP)
        self.repo.finish(claimed, ExecutionResult(True), 'completed', stamp=STAMP)
        _, turn = self.auto_run()
        self.assertEqual(self.records.list(limit=1)['total'], 2)
        self.assertEqual(len(self.records.list(limit=1)['records']), 1)
        self.assertEqual(self.records.list(kind='auto')['records'][0]['id'], 'auto:' + turn)
        self.assertEqual(self.records.list(status='running')['total'], 1)
        self.assertEqual(self.records.list(query='查询')['total'], 1)
        self.assertEqual(self.records.list(query='%')['total'], 0)
        self.assertIsNone(self.records.detail('auto:../../secret'))
        for values in ({'kind': 'bogus'}, {'limit': 0}, {'query': 'x' * 201}):
            with self.assertRaises(ValueError):
                self.records.list(**values)

    def test_event_limit_is_explicit_and_does_not_silently_cap_at_eighty(self):
        _, turn = self.auto_run()
        recorder = Recorder(self.store, 'auto:' + turn)
        for i in range(505):
            recorder.emit('step', step_id=str(i))
        record = self.records.detail('auto:' + turn)
        self.assertEqual(len(record['steps']), 500)
        self.assertTrue(record['warnings'])

    def test_stop_respects_running_identity_and_suppresses_late_notification(self):
        self.work()
        claimed = self.repo.claim(STAMP)
        key = 'work:' + claimed['run_id']
        self.assertTrue(self.records.detail(key)['can_stop'])
        self.records.cancel(key, self.service, self.auto)
        self.repo.finish(claimed, ExecutionResult(True), 'completed', text='should not send', stamp=STAMP)
        self.assertEqual(self.repo.rows('work_notifications'), [])
        task, turn = self.auto_run()
        self.records.cancel('auto:' + turn, self.service, self.auto)
        self.assertEqual(self.auto.get(task['id'])['status'], 'paused')
        with self.assertRaises(ValueError):
            self.records.cancel('auto:' + turn, self.service, self.auto)


class TestExecutionHTTP(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        with patch.object(Store, 'import_legacy'):
            self.server = Console(('127.0.0.1', 0), Path(self.temp.name) / 'test.sqlite3', 'test-password')
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, path, body=None, auth=True, csrf=True):
        connection = http.client.HTTPConnection('127.0.0.1', self.server.server_port)
        headers = {'Cookie': 'reminder_session=' + self.server.session} if auth else {}
        if csrf:
            headers['X-Reminder-Token'] = self.server.token
        data = json.dumps(body) if body is not None else None
        connection.request('POST' if body is not None else 'GET', path, data, headers)
        response = connection.getresponse()
        result = (response.status, response.read(), dict(response.getheaders()))
        connection.close()
        return result

    def test_routes_validate_input_and_require_existing_auth(self):
        self.assertEqual(self.request('/api/activity', auth=False)[0], 401)
        self.assertEqual(self.request('/api/activity')[0], 200)
        self.assertEqual(self.request('/api/activity?limit=bad')[0], 400)
        self.assertEqual(self.request('/api/activity?kind=other')[0], 400)
        self.assertEqual(self.request('/api/activity/work:missing')[0], 404)
        self.assertEqual(self.request('/api/activity/cancel', {'id': 'work:missing'}, csrf=False)[0], 403)
        self.assertEqual(self.request('/api/activity/cancel', {'id': 'work:missing'})[0], 400)
        for asset in ('/execution.js', '/execution.css'):
            self.assertEqual(self.request(asset)[0], 200)

    def test_timeline_route_and_assets(self):
        status, raw, _ = self.request('/api/timeline?days=30')
        self.assertEqual(status, 200)
        payload = json.loads(raw)
        self.assertEqual(payload['days'], 30)
        self.assertIn('events', payload)
        self.assertEqual(self.request('/api/timeline?days=0')[0], 400)
        for asset in ('/timeline.js', '/timeline.css'):
            self.assertEqual(self.request(asset)[0], 200)

    def test_runtime_messages_and_acceptance_use_authenticated_application_boundary(self):
        task=self.server.task_service.create({'title':'提醒','action':'notify','text':'交表'})
        Worker(self.server.repository,self.server.task_service).run_ready()
        key=self.server.executions.list()['records'][0]['id']
        self.assertEqual(self.request('/api/messages',auth=False)[0],401)
        status,raw,_=self.request('/api/messages')
        self.assertEqual(status,200);self.assertEqual(len(json.loads(raw)['messages']),1)
        status,raw,_=self.request('/api/runtime/backends')
        self.assertEqual({b['name'] for b in json.loads(raw)['backends']},{'query','scan','mcd','claude-code'})
        body={'id':key,'accepted':True,'evidence':'已核对通知内容'}
        self.assertEqual(self.request('/api/activity/verify',body,csrf=False)[0],403)
        self.assertEqual(self.request('/api/activity/verify',body)[0],200)
        record=json.loads(self.request('/api/activity/'+key)[1])
        self.assertEqual(record['verification'],'accepted')
        self.assertEqual(len(record['runtime']['verifications']),1)

    def test_artifact_download_has_attachment_headers_and_cannot_read_arbitrary_paths(self):
        base = Path(self.temp.name)
        task = self.server.auto.create({'title': '测试', 'prompt': '生成报告', 'cwd': str(base)})
        self.server.auto.start(task['id'])
        turn = self.server.auto.begin_turn(task['id'])
        (base / 'report.md').write_text('报告', encoding='utf-8')
        parser = CliEvidence(Recorder(self.server.store, 'auto:' + turn).emit, turn)
        for event in tools():
            parser.consume(event)
        data = self.server.executions.detail('auto:' + turn)
        url = data['artifacts'][0]['url']
        self.assertEqual(self.request(url, auth=False)[0], 401)
        status, content, headers = self.request(url)
        self.assertEqual(status, 200)
        self.assertEqual(content.decode(), '报告')
        self.assertIn('attachment;', headers['Content-Disposition'])
        self.assertEqual(headers['X-Content-Type-Options'], 'nosniff')
        (base / 'report.md').write_bytes(b'x' * (2 * 1024 * 1024 + 1))
        self.assertEqual(self.request(url)[0], 400)
        (base / 'report.md').unlink()
        self.assertEqual(self.request(url)[0], 404)
        self.assertEqual(self.request('/api/activity/auto:' + turn + '/artifacts/test.sqlite3')[0], 404)


if __name__ == '__main__':
    unittest.main()
