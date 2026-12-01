"""Title arrival, bounded polling, one-shot inference, and rename/restart races."""
import json
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.local_window_titles import NativeTitles, WindowTitles, generate_title, decode_title, POLL_SECONDS
from app.local_windows import LocalWindows
from chat_history.sources import Source
import test_local_windows as fixtures

NATIVE = '11111111-1111-4111-8111-111111111111'


class WindowTitleTests(unittest.TestCase):
    setUp = fixtures.LocalWindowTests.setUp
    window = fixtures.LocalWindowTests.window
    submit = fixtures.LocalWindowTests.submit
    final = fixtures.LocalWindowTests.final

    def configure(self, reader=None, generator=None):
        self.clock = 100
        self.reader = reader if reader is not None else Mock(return_value='')
        self.generator = generator if generator is not None else Mock(return_value='整理求职进展')
        self.service.titles = WindowTitles(self.service, self.reader, self.generator, lambda: self.clock)
        window = self.window()
        self.submit(window, '你好，能帮我整理一下求职进展和面试安排吗')
        self.service.bridge.sessions[window['session_key']]['agent_session_id'] = NATIVE
        self.service.reconcile(window['id'])
        return window

    def poll(self, advance=0):
        self.clock += advance
        self.service.titles.poll()

    def joined(self):
        self.service.titles.worker.join(2)
        self.assertFalse(self.service.titles.worker.is_alive())

    def test_delayed_native_title_emits_one_event_then_stops_reading(self):
        w = self.configure()
        self.poll()
        before = self.service.snapshot(w['id'])
        self.reader.return_value = '求职进展与面试安排'
        self.poll(2)
        after = self.service.snapshot(w['id'])
        self.assertEqual(after['window']['title'], '求职进展与面试安排')
        self.assertEqual(after['window']['title_source'], 'native')
        self.assertEqual(after['window']['updated_at'], before['window']['updated_at'])
        self.assertEqual(after['messages'], before['messages'])
        self.assertEqual(after['cursor'], before['cursor'] + 1)
        self.poll(30)
        self.assertEqual(self.reader.call_count, 2)
        self.generator.assert_not_called()
        self.assertEqual(len(self.service.bridge.sent), 1)

    def test_missing_native_title_is_generated_once_and_survives_restart(self):
        w = self.configure()
        self.poll(); self.poll(16); self.joined()
        after = self.service.snapshot(w['id'])
        self.assertEqual(after['window']['title_source'], 'generated')
        self.assertEqual(after['window']['title'], '整理求职进展')
        self.poll(100)
        self.generator.assert_called_once()
        restarted = LocalWindows(self.store, fixtures.FakeBridge, start=False)
        self.addCleanup(restarted.close)
        self.assertEqual(restarted.window(w['id'])['title'], '整理求职进展')
        self.assertEqual(restarted.window(w['id'])['title_source'], 'generated')
        with self.store.connect() as db:
            self.assertEqual(db.execute('SELECT state FROM local_window_title_jobs').fetchone()[0], 'completed')

    def test_generation_does_not_block_reconcile_and_cannot_overwrite_manual_name(self):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        def generate(text):
            entered.set(); release.wait(3)
            return '迟到的自动标题'
        w = self.configure(generator=generate)
        self.poll(); self.poll(16)
        self.assertTrue(entered.wait(1))
        self.service.reconcile(w['id'])
        self.service.update(w['id'], {'title': '我手动起的名字'})
        release.set(); self.joined()
        self.assertEqual(self.service.window(w['id'])['title'], '我手动起的名字')
        self.assertEqual(self.service.window(w['id'])['title_source'], 'custom')

    def test_native_arriving_during_generation_wins_and_later_titles_stay_stable(self):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        def generate(text):
            entered.set(); release.wait(3)
            return '补生成的标题'
        w = self.configure(generator=generate)
        self.poll(); self.poll(16); self.assertTrue(entered.wait(1))
        self.reader.return_value = '原生标题'
        self.poll(2)
        release.set(); self.joined()
        self.reader.return_value = '新的话题标题'
        self.poll(40)
        self.assertEqual(self.service.window(w['id'])['title'], '原生标题')

    def test_failure_has_no_model_retry_even_after_restart_and_native_can_arrive_later(self):
        w = self.configure(generator=Mock(side_effect=TimeoutError('private gateway detail')))
        self.poll(); self.poll(16); self.joined()
        self.poll(15)
        self.generator.assert_called_once()
        restarted = LocalWindows(self.store, fixtures.FakeBridge, start=False, title_reader=self.reader,
                                 title_generator=self.generator, title_clock=lambda: self.clock)
        self.addCleanup(restarted.close)
        restarted.titles.poll(); self.clock += 16; restarted.titles.poll()
        self.generator.assert_called_once()
        self.reader.return_value = '后来生成的原生标题'
        self.clock += 2; restarted.titles.poll()
        self.assertEqual(restarted.window(w['id'])['title'], '后来生成的原生标题')
        with self.store.connect() as db:
            job = dict(db.execute('SELECT * FROM local_window_title_jobs').fetchone())
        self.assertEqual(job['error'], 'TimeoutError')
        self.assertNotIn('private', json.dumps(job))

    def test_polling_expires_and_empty_custom_archived_windows_do_not_generate(self):
        w = self.configure(reader=Mock(return_value=None))
        self.poll(); calls = self.reader.call_count
        # An interrupted previous attempt must never be retried, even after restart.
        with self.store.connect() as db:
            db.execute("INSERT INTO local_window_title_jobs(window_id,state,started_at) VALUES(?,'running','before restart')", (w['id'],))
        self.poll(POLL_SECONDS + 1)
        self.assertEqual(self.reader.call_count, calls)
        self.generator.assert_not_called()
        self.service.update(w['id'], {'title': '自定名字'})
        self.window()  # empty windows have nothing to summarize
        self.poll(20)
        self.generator.assert_not_called()

    def test_native_io_errors_do_not_break_reconciliation_or_repeat_generation(self):
        w = self.configure(reader=Mock(side_effect=OSError('offline WSL')))
        self.poll(); self.poll(16); self.joined()
        self.assertEqual(self.service.window(w['id'])['title_source'], 'generated')
        self.service.reconcile(w['id'])


class NativeTitleTests(unittest.TestCase):
    setUp = fixtures.LocalWindowTests.setUp

    def reader(self):
        root = self.root / 'claude'
        path = root / 'project' / (NATIVE + '.jsonl')
        path.parent.mkdir(parents=True)
        self.native = path
        return NativeTitles(self.root, lambda: [Source('claude', 'claude', root, 'wsl', 'Claude')])

    def write(self, *rows, mode='wb'):
        with self.native.open(mode) as stream:
            for row in rows:
                stream.write((json.dumps(row, ensure_ascii=False) + '\n').encode())

    def test_appended_title_partial_lines_priority_and_unchanged_file(self):
        reader = self.reader()
        self.write({'type': 'user', 'sessionId': NATIVE, 'message': {'role': 'user', 'content': '首句'}})
        self.assertEqual(reader(NATIVE), '')
        with self.native.open('ab') as stream:
            stream.write(b'{"type":"ai-title","aiTitle":')
        self.assertIsNone(reader(NATIVE))
        with self.native.open('ab') as stream:
            stream.write('"实际标题"}\n'.encode())
        self.assertEqual(reader(NATIVE), '实际标题')
        self.write({'type': 'custom-title', 'customTitle': '手动名称'},
                   {'type': 'ai-title', 'aiTitle': '另一个标题'},
                   {'type': 'summary', 'summary': '摘要'}, mode='ab')
        self.assertEqual(reader(NATIVE), '手动名称')
        with patch.object(Path, 'open', side_effect=AssertionError('unchanged files must not be read')):
            self.assertEqual(reader(NATIVE), '手动名称')

    def test_large_tool_record_is_scanned_in_bounded_chunks_and_title_is_not_missed(self):
        reader = self.reader()
        self.write({'type': 'assistant', 'payload': 'x' * 3500}, {'type': 'ai-title', 'aiTitle': '大文件末尾的标题'})
        with patch('app.local_window_titles.SCAN_BYTES', 1024):
            for _ in range(8):
                result = reader(NATIVE)
                if result is not None:
                    break
        self.assertEqual(result, '大文件末尾的标题')

    def test_invalid_ids_sidechains_and_truncated_transcripts(self):
        reader = self.reader()
        self.write({'type': 'ai-title', 'aiTitle': '子代理标题', 'isSidechain': True},
                   {'type': 'ai-title', 'aiTitle': '其他会话', 'sessionId': 'other'},
                   {'type': 'ai-title', 'aiTitle': '正确标题'})
        self.assertEqual(reader('../anything'), '')
        self.assertEqual(reader(NATIVE), '正确标题')
        self.write({'type': 'ai-title', 'aiTitle': '重建标题'})
        self.assertEqual(reader(NATIVE), '重建标题')

    def test_same_size_rewrite_and_malformed_metadata(self):
        reader = self.reader()
        self.write({'type': 'ai-title', 'aiTitle': '旧标题'})
        self.assertEqual(reader(NATIVE), '旧标题')
        self.write({'type': 'ai-title', 'aiTitle': '新标题'})
        self.assertEqual(reader(NATIVE), '新标题')
        self.write({'type': []}, {'type': 'custom-title', 'customTitle': '有效名称'}, mode='ab')
        self.assertEqual(reader(NATIVE), '有效名称')


class TitleGatewayTests(unittest.TestCase):
    setUp = fixtures.LocalWindowTests.setUp

    def test_gateway_request_is_short_tool_free_and_uses_only_first_prompt(self):
        (self.root / 'manager.key').write_text('not-a-real-secret')
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.read.return_value = json.dumps({'content': [{'type': 'text', 'text': '{"title":"求职安排"}'}]}).encode()
        opener = Mock(); opener.open.return_value = response
        with patch('app.local_window_titles.urllib.request.build_opener', return_value=opener):
            self.assertEqual(generate_title(self.store, 'a' * 9000), '求职安排')
        request = opener.open.call_args.args[0]
        body = json.loads(request.data)
        self.assertEqual(body['max_tokens'], 512)
        self.assertEqual(body['thinking'], {'type': 'disabled'})
        self.assertFalse(body['stream'])
        self.assertNotIn('tools', body)
        self.assertLessEqual(len(json.loads(body['messages'][0]['content'])['first_message']), 3000)
        self.assertEqual(opener.open.call_args.kwargs['timeout'], 20)

    def test_only_complete_final_title_is_used_when_gateway_wraps_json(self):
        for text in ['```json\n{"title":"面试安排"}\n```',
                     'Auxiliary model preamble\n{"title":"面试安排"}']:
            self.assertEqual(decode_title({'content': [{'type':'text','text':text}], 'stop_reason':'end_turn'}), '面试安排')

    def test_truncated_or_non_title_output_never_becomes_a_visible_name(self):
        for result in [
            {'content':[{'type':'text','text':'{"title":"不完整"}'}], 'stop_reason':'max_tokens'},
            {'content':[{'type':'text','text':'I need to analyze this before naming it'}]},
            {'content':[{'type':'text','text':'{"title":"先出现的标题"} followed by more analysis'}]},
        ]:
            with self.assertRaises(ValueError):
                decode_title(result)


if __name__ == '__main__':
    unittest.main()
