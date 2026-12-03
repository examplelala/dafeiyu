"""History pagination and incremental recovery use isolated bridge fixtures."""
import json
import io
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import test_local_windows as fixtures


class WindowHistoryTests(unittest.TestCase):
    setUp = fixtures.LocalWindowTests.setUp
    window = fixtures.LocalWindowTests.window
    submit = fixtures.LocalWindowTests.submit
    final = fixtures.LocalWindowTests.final

    def seed(self, window, count):
        ids = []
        with self.store.connect() as db:
            for index in range(count):
                identity = '%032x' % (index + 1)
                db.execute('''INSERT INTO local_window_turns(id,window_id,client_id,text,status,final_text,created_at,finished_at)
                    VALUES(?,?,?,?,'completed',?,'2026-12-02T12:00:00','2026-12-02T12:00:01')''',
                           (identity, window['id'], identity, 'question ' + str(index), 'answer ' + str(index)))
                self.service._event(db, window['id'], identity, 'turn_result', {'final_text': 'answer ' + str(index)})
                ids.append(identity)
        return ids

    def sync(self, window, previous):
        return self.service.snapshot(window['id'], after=previous['cursor'], start=previous['turns'][0]['position'], revision=previous['revision'])

    def test_anchor_paging_covers_all_turns_even_when_a_new_turn_arrives(self):
        window = self.window()
        ids = self.seed(window, 43)
        page = self.service.snapshot(window['id'])
        self.assertEqual([t['id'] for t in page['turns']], ids[-20:])
        self.assertTrue(page['has_older'])
        self.submit(window, 'new while paging', 'f' * 32)
        older = self.service.snapshot(window['id'], before=page['before'])
        oldest = self.service.snapshot(window['id'], before=older['before'])
        combined = oldest['turns'] + older['turns'] + page['turns']
        self.assertEqual([t['id'] for t in combined], ids)
        self.assertFalse(oldest['has_older'])
        self.assertTrue(all(m.get('turn_id') in ids for m in page['messages']))

    def test_unchanged_sync_never_decodes_journal_payloads(self):
        window = self.window()
        self.seed(window, 3)
        first = self.service.snapshot(window['id'])
        with patch('app.local_window_history.json.loads', side_effect=AssertionError('payload decoded')):
            result = self.sync(window, first)
        self.assertTrue(result['unchanged'])
        self.assertNotIn('messages', result)

    def test_delta_contains_new_turn_and_status_changes_without_replaying_old_messages(self):
        window = self.window()
        ids = self.seed(window, 3)
        first = self.service.snapshot(window['id'])
        turn = self.submit(window, 'next', 'f' * 32)
        delta = self.sync(window, first)
        self.assertTrue(delta['delta'])
        self.assertEqual([t['id'] for t in delta['turns']], [turn])
        self.assertTrue(all(m['turn_id'] == turn for m in delta['messages']))
        active = self.service.snapshot(window['id'])
        # Reconciliation may update status without appending a stream event.
        with self.store.connect() as db:
            db.execute("UPDATE local_window_turns SET status='waiting' WHERE id=?", (turn,))
        updated = self.sync(window, active)
        self.assertEqual(updated['cursor'], active['cursor'])
        self.assertEqual(updated['turns'][0]['status'], 'waiting')
        self.assertNotIn(ids[0], [t['id'] for t in updated['turns']])

    def test_streaming_projection_decodes_only_latest_progress_and_keeps_old_attachments(self):
        window = self.window()
        turn = self.submit(window)
        prefix = '__cc_connect_progress_card_v1__:'
        with self.store.connect() as db:
            self.service._event(db, window['id'], turn, 'file', {'file_name': 'result.txt', 'data': 'YQ=='})
            for index in range(1100):
                self.service._event(db, window['id'], turn, 'update_message', {'content': prefix + json.dumps({'items': [{'kind': 'tool_use', 'text': str(index)}]})})
            self.service._event(db, window['id'], turn, 'delete_message', {})
        from app.local_windows import progress_content
        with patch('app.local_windows.progress_content', wraps=progress_content) as decoder:
            snapshot = self.service.snapshot(window['id'])
        self.assertEqual(decoder.call_count, 1)
        self.assertEqual(next(m for m in snapshot['messages'] if m['type'] == 'progress')['progress']['items'][0]['text'], '1099')
        self.assertEqual(next(m for m in snapshot['messages'] if m['type'] == 'file')['text'], 'result.txt')
        self.final(window, turn)
        self.service.snapshot(window['id'])
        with patch('app.local_windows.progress_content', side_effect=AssertionError('cached turn rebuilt')):
            self.service.snapshot(window['id'])

    def test_permissions_follow_current_turn_and_submission_sequence(self):
        window = self.window()
        turn = self.submit(window)
        prompt = {'request_id': 'question', 'is_question': True}
        with self.store.connect() as db:
            self.service._event(db, window['id'], turn, 'permission', prompt)
            self.service._event(db, window['id'], turn, 'permission_submitted', {'request_id': 'question'})
        first = self.service.snapshot(window['id'])
        self.assertEqual(first['permission'], prompt)
        self.assertEqual(first['permission_submitted']['request_id'], 'question')
        with self.store.connect() as db:
            self.service._event(db, window['id'], turn, 'permission', None)
        delta = self.sync(window, first)
        self.assertIsNone(delta['permission'])
        self.assertIsNone(delta['permission_submitted'])

    def test_invalid_paging_and_reset_cursor(self):
        window = self.window()
        self.seed(window, 2)
        for options in ({'limit': 0}, {'limit': 101}, {'before': -1}, {'after': True}, {'before': 1, 'after': 2}, {'start': 3}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.service.snapshot(window['id'], **options)
        reset = self.service.snapshot(window['id'], after=999999, start=1)
        self.assertFalse(reset['delta'])
        self.assertEqual(len(reset['turns']), 2)

    def test_loaded_history_beyond_one_hundred_turns_survives_incremental_sync(self):
        window = self.window()
        ids = self.seed(window, 125)
        all_turns = self.service.snapshot(window['id'], limit=100)
        older = self.service.snapshot(window['id'], before=all_turns['before'], limit=100)
        result = self.service.snapshot(window['id'], after=all_turns['cursor'], start=older['before'])
        self.assertTrue(result['delta'])
        self.assertEqual(result['before'], older['before'])
        self.assertFalse(result['has_older'])
        self.assertEqual([t['id'] for t in result['turns']], [ids[-1]])

    def test_new_event_stream_skips_history_and_resumed_stream_coalesces_invalidations(self):
        from app.local_window_routes import stream
        window = self.window()
        self.seed(window, 3)
        class Once:
            done = False
            def is_set(self): return self.done
            def wait(self, duration): self.done = True
        def read(path):
            output = io.BytesIO()
            handler = SimpleNamespace(path=path, headers={}, wfile=output, send_response=lambda code: None,
                                      send_header=lambda k,v: None, end_headers=lambda: None, authenticated=lambda: True)
            with patch.object(self.service, 'stopped', Once()):
                stream(handler, self.service)
            return output.getvalue().decode()
        initial = read('/api/local-windows/events')
        self.assertIn('event: connection', initial)
        self.assertNotIn('event: changed', initial)
        resumed = read('/api/local-windows/events?after=0')
        self.assertEqual(resumed.count('event: changed'), 1)
        self.assertIn(window['id'], resumed)


if __name__ == '__main__':
    unittest.main()
