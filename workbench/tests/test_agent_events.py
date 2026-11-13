"""Message delivery before final completion, reconnection and history races."""
import http.client
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parents[1])]
from app.agent_events import AgentEvents
from app import agent_chat
from serve import Console

CHAT = agent_chat.AGENTS['bailong']['chat_id']


def record(key, identity='m1', text='过程回复', deleted=False, chat=CHAT):
    return {'event_id': key, 'chat_id': chat, 'deleted': deleted,
            'message': {'message_id': identity, 'create_time': '1794270000000',
                        'sender': {'sender_type': 'app'}, 'msg_type': 'text',
                        'body': {'content': json.dumps({'text': text})}}}


class AgentEventsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.journals = self.root/'journal'
        self.journals.mkdir()
        self.feed = AgentEvents(self.journals, self.root/'events.sqlite3')
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(self.feed.close)

    def append(self, value):
        with (self.journals/'app-1.jsonl').open('ab') as stream:
            stream.write((json.dumps(value)+'\n').encode())
        self.feed.scan()

    def test_separate_messages_edits_deletions_and_cross_agent_isolation(self):
        self.append(record('one'))
        first = self.feed.read('bailong', 0)
        self.assertEqual(len(first), 1)
        self.assertEqual(first[0][2]['message']['text'], '过程回复')
        self.assertEqual(self.feed.read('daxiaojie', 0), [])
        self.append(record('two', text='已完成'))
        self.append(record('three', 'final', '最终回答'))
        later = self.feed.read('bailong', first[0][1])
        self.assertEqual([e[2]['message']['text'] for e in later], ['已完成', '最终回答'])
        self.assertEqual([r['text'] for r in self.feed.snapshot('bailong')['messages']], ['已完成', '最终回答'])
        self.append(record('four', deleted=True))
        self.assertEqual([r['id'] for r in self.feed.snapshot('bailong')['messages']], ['final'])

    def test_partial_lines_replay_restart_and_duplicate_source_records(self):
        raw = json.dumps(record('one')).encode()
        path = self.journals/'app-1.jsonl'
        path.write_bytes(raw[:20]);self.feed.scan()
        self.assertEqual(self.feed.read('bailong', 0), [])
        with path.open('ab') as f: f.write(raw[20:]+b'\n')
        self.feed.scan();seq = self.feed.read('bailong', 0)[0][1]
        self.append(record('one'))
        self.assertEqual(self.feed.read('bailong', seq), [])
        other = AgentEvents(self.journals, self.root/'events.sqlite3')
        try:
            other.scan()
            self.assertEqual(len(other.read('bailong', 0)), 1)
            self.assertEqual(other.read('bailong', 999)[0][0], 'reset')
        finally: other.close()

    def test_recent_source_card_wins_over_stale_history(self):
        event = record('card')
        event['message'].update(msg_type='interactive', body={'content': json.dumps({
            'schema': '2.0', 'header': {'title': {'tag':'plain_text','content':'已完成'}, 'template':'green'},
            'body': {'elements':[{'tag':'markdown','content':'**真实进展**'}]}})})
        self.append(event)
        data = self.feed.snapshot('bailong', [{'id':'m1', 'type':'text', 'text':'旧状态'}])
        self.assertEqual(data['messages'][0]['card']['title'], '已完成')
        self.assertEqual(data['messages'][0]['card']['markdown'], '**真实进展**')
        self.assertGreater(data['cursor'], 0)


class AgentEventsHTTPTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.server = Console(('127.0.0.1', 0), Path(self.temp.name)/'test.sqlite3', 'password', allow_local=True)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.close)

    def close(self):
        self.server.shutdown();self.server.server_close();self.thread.join(2);self.temp.cleanup()

    def connect(self, cursor=None):
        connection = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=3)
        headers = {'Last-Event-ID': str(cursor)} if cursor is not None else {}
        connection.request('GET', '/api/agents/bailong/events', headers=headers)
        response = connection.getresponse()
        self.addCleanup(connection.close)
        return response

    def event(self, response):
        event = {}
        while True:
            line = response.fp.readline().decode().rstrip('\r\n')
            if not line:
                if 'data' in event: return event
                continue
            if ': ' in line:
                key, value = line.split(': ', 1);event[key] = value

    def test_stream_flushes_process_reply_before_final_and_replays_after_disconnect(self):
        response = self.connect()
        self.assertEqual(response.status, 200)
        self.assertIn('text/event-stream', response.getheader('Content-Type'))
        self.assertEqual(response.getheader('X-Accel-Buffering'), 'no')
        self.assertEqual(self.event(response)['event'], 'reset')
        feed = self.server.agent_events()
        feed.directory.mkdir(exist_ok=True)
        journal = feed.directory/'app.jsonl'
        journal.write_text(json.dumps(record('first'))+'\n')
        feed.scan()
        first = self.event(response)
        self.assertEqual(json.loads(first['data'])['message']['text'], '过程回复')
        response.close()
        with journal.open('a') as f: f.write(json.dumps(record('final', 'm2', '最终回答'))+'\n')
        feed.scan()
        reconnect = self.connect(first['id'])
        second = self.event(reconnect)
        self.assertEqual(json.loads(second['data'])['message']['text'], '最终回答')
        reconnect.close()

    def test_stream_requires_login_and_rejects_unknown_agent(self):
        self.server.allow_local = False
        response = self.connect();self.assertEqual(response.status, 401);response.read()
        self.server.allow_local = True
        c = http.client.HTTPConnection('127.0.0.1', self.server.server_port)
        c.request('GET','/api/agents/nope/events');r=c.getresponse();self.assertEqual(r.status,404);r.read();c.close()
