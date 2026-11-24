"""Full transcript injection merges pet memory with the workbench journal."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from companion import common, service


class Conversations:
    def __init__(self, rows):
        self.rows = rows

    def recent(self, prefixes, limit=2000):
        return self.rows


class Application:
    def __init__(self, rows, captured=None):
        self.conversations = Conversations(rows)
        self.captured = captured

    def chat(self, body, model, progress_factory=None, deadline_seconds=90, fingerprint_messages=None):
        if self.captured is not None:
            self.captured.update(body=body, deadline_seconds=deadline_seconds,
                                 fingerprint_messages=fingerprint_messages)
        return {'type': 'message', 'content': [{'type': 'text', 'text': '好的。'}]}


class TranscriptTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for module in (common, service):
            patcher = patch.object(module, 'DATA', self.root)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.fish = service.FishService()

    def write_memory(self, messages):
        path = self.root / 'pet-home/dsh-pet/memory.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({'main': {'main': {'messages': messages}}}, ensure_ascii=False), encoding='utf-8')

    def test_merges_native_history_with_journal_and_current_question(self):
        self.write_memory([
            {'role': 'user', 'content': '旧问题', 'ts': 1700000000000},
            {'role': 'assistant', 'content': '旧回答', 'ts': 1700000001000},
        ])
        self.fish.application = Application([
            {'role': 'user', 'text': '旧问题', 'created_at': '2023-11-14T22:13:20+00:00'},
            {'role': 'assistant', 'text': '旧回答', 'created_at': '2023-11-14T22:13:21+00:00'},
            {'role': 'user', 'text': '只要工作台的问题', 'created_at': '2023-11-14T22:14:00+00:00'},
        ])
        history = self.fish.full_history({'messages': [{'role': 'user', 'content': '现在的问题'}]})
        self.assertEqual([row['content'] for row in history],
                         ['旧问题', '旧回答', '只要工作台的问题', '现在的问题'])
        self.assertEqual(history[-1]['role'], 'user')

    def test_same_phrase_at_another_time_is_not_deduplicated(self):
        self.write_memory([
            {'role': 'user', 'content': '好', 'ts': 1700000000000},
            {'role': 'assistant', 'content': '嗯', 'ts': 1700000001000},
            {'role': 'user', 'content': '好', 'ts': 1700009999000},
            {'role': 'assistant', 'content': '嗯', 'ts': 1700010000000},
        ])
        self.fish.application = Application([])
        history = self.fish.full_history({'messages': [{'role': 'user', 'content': '新问题'}]})
        self.assertEqual([row['content'] for row in history], ['好', '嗯', '好', '嗯', '新问题'])

    def test_native_turn_with_one_timestamp_keeps_question_before_answer(self):
        # DSH-PET stamps both messages when generation finishes.
        self.write_memory([
            {'role': 'user', 'content': '旧问题', 'ts': 1700000000000},
            {'role': 'assistant', 'content': '旧回答', 'ts': 1700000000000},
        ])
        self.fish.application = Application([
            {'role': 'user', 'text': '旧问题', 'created_at': '2023-11-14T22:13:19+00:00'},
            {'role': 'assistant', 'text': '旧回答', 'created_at': '2023-11-14T22:13:20+00:00'},
        ])
        history = self.fish.full_history({'messages': [{'role': 'user', 'content': '新问题'}]})
        self.assertEqual([row['content'] for row in history], ['旧问题', '旧回答', '新问题'])

    def test_repeated_phrases_in_quick_successive_turns_survive_mirror_dedup(self):
        self.write_memory([
            {'role': 'user', 'content': '好', 'ts': 1700000000000},
            {'role': 'assistant', 'content': '嗯', 'ts': 1700000000000},
            {'role': 'user', 'content': '好', 'ts': 1700000010000},
            {'role': 'assistant', 'content': '嗯', 'ts': 1700000010000},
        ])
        self.fish.application = Application([
            {'role': role, 'text': text, 'created_at': stamp}
            for stamp in ('2023-11-14T22:13:20+00:00', '2023-11-14T22:13:30+00:00')
            for role, text in (('user', '好'), ('assistant', '嗯'))
        ])
        history = self.fish.full_history({'messages': [{'role': 'user', 'content': '新问题'}]})
        self.assertEqual([row['content'] for row in history], ['好', '嗯', '好', '嗯', '新问题'])

    def test_budget_keeps_the_latest_complete_pair_in_native_order(self):
        self.write_memory([
            {'role': 'user', 'content': '旧问题', 'ts': 1700000000000},
            {'role': 'assistant', 'content': '旧回答', 'ts': 1700000000000},
            {'role': 'user', 'content': '新问题', 'ts': 1700000010000},
            {'role': 'assistant', 'content': '新回答', 'ts': 1700000010000},
        ])
        self.fish.application = Application([])
        with patch.object(service, 'TRANSCRIPT_BUDGET', 8):
            history = self.fish.full_history({'messages': [{'role': 'user', 'content': '继续'}]})
        self.assertIn('更早的 2 条', history[0]['content'])
        self.assertEqual([row['content'] for row in history[1:]], ['新问题', '新回答', '继续'])

    def test_current_question_with_content_blocks_is_appended(self):
        self.fish.application = Application([])
        history = self.fish.full_history({'messages': [
            {'role': 'user', 'content': [{'type': 'text', 'text': '分段问题'}]}]})
        self.assertEqual(history[-1]['content'], '分段问题')

    def test_budget_keeps_newest_and_states_omissions(self):
        self.write_memory([
            {'role': 'user', 'content': '很旧' * 40, 'ts': 1700000000000},
            {'role': 'assistant', 'content': '旧回答' * 40, 'ts': 1700000001000},
        ])
        self.fish.application = Application([])
        with patch.object(service, 'TRANSCRIPT_BUDGET', 60):
            history = self.fish.full_history({'messages': [{'role': 'user', 'content': '新问题'}]})
        self.assertTrue(history[0]['content'].startswith('[更早的'))
        self.assertEqual(history[-1]['content'], '新问题')

    def test_missing_native_memory_falls_back_to_the_request(self):
        self.fish.application = Application([])
        body = {'messages': [{'role': 'user', 'content': '你好'}]}
        self.assertEqual(self.fish.full_history(body), body['messages'])

    def test_model_reply_uses_expanded_history_but_stable_fingerprint(self):
        self.write_memory([{'role': 'user', 'content': '之前说过的话', 'ts': 1700000000000},
                           {'role': 'assistant', 'content': '记得', 'ts': 1700000001000}])
        captured = {}
        self.fish.application = Application([], captured)
        self.fish.reasoner = type('Reasoner', (), {'generate': lambda self, body, tools=None: {}})()
        original = [{'role': 'user', 'content': '再做一次'}]
        status, payload, kind = self.fish.model_reply({'messages': original, 'stream': False})
        self.assertEqual(status, 200)
        self.assertEqual(payload['content'][0]['text'], '好的。')
        self.assertEqual(captured['body']['messages'][-1]['content'], '再做一次')
        self.assertEqual(len(captured['body']['messages']), 3)
        self.assertEqual(captured['fingerprint_messages'], original)
        self.assertEqual(captured['deadline_seconds'], 120)


if __name__ == '__main__':
    unittest.main()
