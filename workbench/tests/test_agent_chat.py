"""Web agent chat: card normalization, session listing, message fetching and sending."""
import json
import subprocess
import sys
import tempfile
import http.client
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app import agent_cards, agent_chat, agent_avatars


def completed(payload, code=0):
    return subprocess.CompletedProcess([], code, json.dumps(payload), "")


class Recorder:
    def __init__(self, payload, code=0):
        self.payload = payload
        self.code = code
        self.calls = []

    def __call__(self, argv, **kwargs):
        self.calls.append(argv)
        return completed(self.payload, self.code)


def cell(text):
    return {'data': {'tag': 'markdown', 'property': {'elements': [
        {'tag': 'plain_text', 'property': {'content': text}}]}}}


def schema2_card():
    inner = {'schema': '2.0',
             'header': {'tag': 'card_header', 'property': {
                 'template': 'green',
                 'title': {'tag': 'plain_text', 'property': {'content': 'CC · 已完成'}}}},
             'body': {'tag': 'body', 'property': {'elements': [
                 {'tag': 'markdown', 'property': {'elements': [
                     {'tag': 'plain_text', 'property': {'content': '共 2 条'}},
                     {'tag': 'br', 'property': {}},
                     {'tag': 'plain_text', 'property': {'content': '重点', 'textStyle': {'attributes': ['bold']}}},
                     {'tag': 'code_span', 'property': {'content': 'ls'}}]}},
                 {'tag': 'code_block', 'property': {'language': 'bash',
                                                    'contents': [{'contents': [{'content': 'pwd'}]}]}},
                 {'tag': 'list', 'property': {'items': [
                     {'elements': [{'tag': 'plain_text', 'property': {'content': '第一项'}}], 'level': 0, 'type': 'ul'}]}},
                 {'tag': 'table', 'property': {
                     'columns': [{'name': '0', 'displayName': '项'}, {'name': '1', 'displayName': '值'}],
                     'rows': [{'0': cell('a<b'), '1': cell('1')}]}}]}}}
    return json.dumps({'json_card': json.dumps(inner), 'card_schema': 2})


def schema1_permission_card():
    inner = {'header': {'tag': 'card_header', 'property': {
        'template': 'orange',
        'title': {'tag': 'plain_text', 'property': {'content': '权限请求'}}}},
        'body': {'elements': [
            {'tag': 'markdown_v1', 'property': {'elements': [
                {'tag': 'plain_text', 'property': {'content': 'Agent 想要使用 '}},
                {'tag': 'plain_text', 'property': {'content': 'Bash', 'textStyle': {'attributes': ['bold']}}},
                {'tag': 'br', 'property': {}},
                {'tag': 'plain_text', 'property': {'content': 'rm -rf /tmp/x'}}]}},
            {'tag': 'column_set', 'property': {'columns': [
                {'tag': 'column', 'property': {'elements': [
                    {'tag': 'button', 'property': {'type': 'primary', 'disabled': False,
                                                   'text': {'tag': 'plain_text', 'property': {'content': '允许'}}}},
                    {'tag': 'button', 'property': {'type': 'danger', 'disabled': False,
                                                   'text': {'tag': 'plain_text', 'property': {'content': '拒绝'}}}},
                    {'tag': 'button', 'property': {'type': 'default', 'disabled': False,
                                                   'text': {'tag': 'plain_text', 'property': {'content': '允许所有 (本次会话)'}}}}]}}]}}]}}
    return json.dumps({'json_card': json.dumps(inner), 'card_schema': 1})


class CardNormalizerTests(unittest.TestCase):
    def test_schema2_card_becomes_markdown(self):
        card = agent_cards.normalize_card(schema2_card())
        self.assertEqual(card['title'], 'CC · 已完成')
        self.assertEqual(card['color'], 'green')
        self.assertIn('**重点**', card['markdown'])
        self.assertIn('`ls`', card['markdown'])
        self.assertIn('```bash\npwd\n```', card['markdown'])
        self.assertIn('- 第一项', card['markdown'])
        self.assertIn('| 项 | 值 |', card['markdown'])
        self.assertIn('a&lt;b', card['markdown'])  # text is escaped, not raw HTML

    def test_schema1_permission_card_keeps_buttons_and_text(self):
        card = agent_cards.normalize_card(schema1_permission_card())
        self.assertEqual(card['title'], '权限请求')
        self.assertIn('Agent 想要使用 **Bash**', card['markdown'])
        self.assertIn('rm -rf /tmp/x', card['markdown'])
        labels = {button['label']: button for button in card['buttons']}
        self.assertEqual(set(labels), {'允许', '拒绝', '允许所有'})
        self.assertTrue(all(button['replyable'] for button in labels.values()))

    def test_text_and_unsupported_messages(self):
        text_item = {'message_id': 'om_t1', 'msg_type': 'text',
                     'create_time': '1794070502514', 'update_time': '1794070502514',
                     'sender': {'sender_type': 'user'},
                     'body': {'content': json.dumps({'text': '你好'})}}
        row = agent_cards.normalize_message(text_item)
        self.assertEqual((row['type'], row['text'], row['sender']), ('text', '你好', 'user'))
        self.assertEqual(row['time'], '11-08 00:55')
        card_item = dict(text_item, message_id='om_c1', msg_type='interactive',
                         sender={'sender_type': 'app'}, body={'content': schema2_card()})
        row = agent_cards.normalize_message(card_item)
        self.assertEqual(row['type'], 'card')
        self.assertEqual(row['sender'], 'bot')
        other = agent_cards.normalize_message(dict(text_item, msg_type='image'))
        self.assertEqual(other['type'], 'unsupported')
        self.assertIsNone(agent_cards.normalize_card('not json'))
        self.assertIsNone(agent_cards.normalize_card('[1, 2]'))

    def test_bad_content_degrades_to_unsupported(self):
        item = {'message_id': 'om_x', 'msg_type': 'interactive', 'create_time': '0',
                'update_time': '0', 'sender': {}, 'body': {'content': 'oops{'}}
        row = agent_cards.normalize_message(item)
        self.assertEqual(row['type'], 'unsupported')
        self.assertEqual(row['time'], '')


class AgentChatTests(unittest.TestCase):
    def setUp(self):
        agent_chat._cache.clear()

    def test_unknown_agent_rejected(self):
        with self.assertRaises(ValueError):
            agent_chat.agent('nobody')

    def test_messages_fetch_and_cache(self):
        items = [
            {'message_id': 'om_t1', 'msg_type': 'text', 'create_time': '1794070502514',
             'update_time': '1794070502514', 'sender': {'sender_type': 'user'},
             'body': {'content': json.dumps({'text': '你好'})}},
            {'message_id': 'om_c1', 'msg_type': 'interactive', 'create_time': '1794070554734',
             'update_time': '1794070554734', 'parent_id': 'om_t1', 'sender': {'sender_type': 'app'},
             'body': {'content': schema2_card()}}]
        run = Recorder({'ok': True, 'data': {'items': items}})
        result = agent_chat.messages('bailong', run=run)
        self.assertEqual(result['chat_id'], 'oc_f55d6d76154d2087089e49a730408884')
        self.assertEqual([row['id'] for row in result['messages']], ['om_t1', 'om_c1'])  # chronological
        self.assertEqual(result['messages'][1]['card']['title'], 'CC · 已完成')
        self.assertIn('raw_card_content', run.calls[0][run.calls[0].index('--params') + 1])
        agent_chat.messages('bailong')  # cache hit: no runner, no subprocess
        self.assertEqual(len(run.calls), 1)

    def test_messages_error_raises(self):
        run = Recorder({'ok': False, 'error': 'forbidden'}, code=1)
        with self.assertRaises(RuntimeError) as ctx:
            agent_chat.messages('daxiaojie', run=run)
        self.assertIn('飞书消息读取失败', str(ctx.exception))

    def test_send_scope_error_carries_authorization_hint(self):
        run = Recorder({'ok': False, 'error': 'missing scope im:message.send_as_user'}, code=1)
        with self.assertRaises(RuntimeError) as ctx:
            agent_chat.send('bailong', '你好', run=run)
        self.assertIn('lark-cli auth login', str(ctx.exception))

    def test_send_success_and_argument_shape(self):
        run = Recorder({'ok': True, 'data': {'message_id': 'om_9'}})
        agent_chat._cache['bailong'] = (0.0, {'stale': True})
        result = agent_chat.send('bailong', '你好', run=run)
        self.assertTrue(result['sent'])
        argv = run.calls[0]
        self.assertEqual(argv[:4], ['lark-cli', 'im', '+messages-send', '--as'])
        self.assertEqual(argv[argv.index('--as') + 1], 'user')
        self.assertNotIn('bailong', agent_chat._cache)  # cache invalidated so the poll sees it

    def test_send_rejects_bad_text(self):
        with self.assertRaises(ValueError):
            agent_chat.send('bailong', '   ')
        with self.assertRaises(ValueError):
            agent_chat.send('bailong', 'x' * 1801)

    def test_sessions_read_from_cc_connect_store(self):
        chat = 'oc_c536264a83a306779a5e5bef1fabe75f'
        user_key = 'feishu:' + chat + ':ou_x'
        store = {'sessions': {
            's1': {'id': 's1', 'name': '', 'agent_session_id': '',
                   'past_agent_session_ids': ['abc123'], 'history': [1, 2],
                   'updated_at': '2026-11-07T10:00:00'},
            's2': {'id': 's2', 'name': '论文', 'agent_session_id': 'def456',
                   'history': None, 'updated_at': '2026-11-08T11:00:00'}},
            'user_sessions': {user_key: ['s1', 's2']},
            'active_session': {user_key: 's2'}}
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            (base / 'daxiaojie_old.json').write_text(json.dumps(
                {'sessions': {}, 'user_sessions': {'feishu:oc_other:ou_y': ['s0']}}), encoding='utf-8')
            (base / 'daxiaojie_new.json').write_text(json.dumps(store), encoding='utf-8')
            (base / 'daxiaojie_new.json.remote.json').write_text('{}', encoding='utf-8')
            with mock.patch.object(agent_chat, '_sessions_dir', return_value=base):
                result = agent_chat.sessions('daxiaojie')
        self.assertTrue(result['available'])
        self.assertEqual(result['active'], 's2')
        rows = {row['id']: row for row in result['sessions']}
        self.assertEqual(rows['s2']['name'], '论文')
        self.assertTrue(rows['s2']['active'])
        self.assertEqual(rows['s1']['agent_session_id'], 'abc123')  # falls back to past ids
        self.assertEqual(rows['s1']['messages'], 2)
        self.assertEqual(rows['s1']['updated'], '2026-11-07 10:00')
        state = agent_chat.state('daxiaojie')
        self.assertEqual(state['open_url'], 'https://applink.feishu.cn/client/chat/open?openChatId=' + chat)

    def test_sessions_missing_store_reports_unavailable(self):
        with tempfile.TemporaryDirectory() as temporary:
            with mock.patch.object(agent_chat, '_sessions_dir', return_value=Path(temporary)):
                result = agent_chat.sessions('bailong')
        self.assertFalse(result['available'])
        self.assertEqual(result['sessions'], [])


class AgentChatHttpTests(unittest.TestCase):
    """Exercise the real HTTP authentication boundary without contacting Feishu."""
    def setUp(self):
        from serve import Console
        self.temporary = tempfile.TemporaryDirectory()
        self.server = Console(('127.0.0.1', 0), Path(self.temporary.name)/'test.sqlite3',
                              remote_password='test-password')
        self.server.public_hosts = {'work.example.com'}
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.cleanup_server)

    def cleanup_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)
        self.temporary.cleanup()

    def request(self, method, path, body=None, headers=None):
        connection = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=5)
        try:
            connection.request(method, path, body, {'Host':'work.example.com', **(headers or {})})
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            connection.close()

    def login(self):
        status, headers, _ = self.request('POST', '/login', 'password=test-password',
            {'Content-Type':'application/x-www-form-urlencoded', 'Origin':'https://work.example.com'})
        self.assertEqual(status, 303)
        self.assertIn('Secure', headers['Set-Cookie'])
        return {'Cookie': headers['Set-Cookie'].split(';')[0]}

    def test_remote_read_requires_login(self):
        with mock.patch.object(agent_chat, 'messages') as fetch, \
                mock.patch.object(agent_avatars, 'avatar') as avatar:
            for path in ['/api/agents', '/api/agents/bailong/state', '/api/agents/daxiaojie/messages', '/api/agents/bailong/avatar']:
                self.assertEqual(self.request('GET', path)[0], 401)
            fetch.assert_not_called()
            avatar.assert_not_called()

    def test_remote_avatar_uses_authenticated_same_origin_image(self):
        headers = self.login()
        with mock.patch.object(agent_avatars, 'avatar', return_value=(b'avatar-fixture', 'image/png')) as avatar:
            status, response_headers, body = self.request('GET', '/api/agents/bailong/avatar', headers=headers)
            self.assertEqual(status, 200)
            self.assertEqual(response_headers['Content-Type'], 'image/png')
            self.assertEqual(response_headers['Cache-Control'], 'private, max-age=3600')
            self.assertEqual(body, b'avatar-fixture')
            avatar.assert_called_once_with('codex-deepseek')

    def test_logged_in_remote_can_list_sessions_and_read_messages(self):
        headers = self.login()
        status, _, body = self.request('GET', '/api/agents', headers=headers)
        self.assertEqual(status, 200)
        self.assertEqual(len(json.loads(body)['agents']), 2)
        with mock.patch.object(agent_chat, 'state', return_value={'sessions':[], 'active':''}) as state, \
                mock.patch.object(agent_chat, 'messages', return_value={'messages':[]}) as fetch:
            for agent_id in ['bailong', 'daxiaojie']:
                self.assertEqual(self.request('GET', '/api/state?view='+agent_id, headers=headers)[0], 200)
                self.assertEqual(self.request('GET', '/api/agents/'+agent_id+'/state', headers=headers)[0], 200)
                self.assertEqual(self.request('GET', '/api/agents/'+agent_id+'/messages', headers=headers)[0], 200)
            self.assertEqual(state.call_count, 2)
            self.assertEqual(fetch.call_count, 2)

    def test_remote_send_requires_session_token_and_matching_origin(self):
        body = json.dumps({'text':'remote fixture'})
        auth = self.login()
        headers = auth | {'Origin':'https://work.example.com', 'X-Reminder-Token':self.server.token,
                          'Content-Type':'application/json'}
        with mock.patch.object(agent_chat, 'send', return_value={'sent':True}) as send:
            self.assertEqual(self.request('POST', '/api/agents/bailong/send', body,
                {k:v for k,v in headers.items() if k != 'Cookie'})[0], 401)
            self.assertEqual(self.request('POST', '/api/agents/bailong/send', body, auth)[0], 403)
            self.assertEqual(self.request('POST', '/api/agents/bailong/send', body,
                headers | {'Origin':'https://other.example.com'})[0], 403)
            send.assert_not_called()
            self.assertEqual(self.request('POST', '/api/agents/bailong/send', body, headers)[0], 200)
            send.assert_called_once_with('bailong', 'remote fixture')

    def test_unconfigured_host_is_rejected_even_with_session(self):
        with mock.patch.object(agent_chat, 'list_agents') as listing:
            headers = self.login() | {'Host':'other.example.com'}
            self.assertEqual(self.request('GET', '/api/agents', headers=headers)[0], 403)
            listing.assert_not_called()


class AgentAvatarTests(unittest.TestCase):
    def setUp(self):
        agent_avatars._cache.clear()
        agent_avatars._retry_at.clear()

    def test_cache_and_temporary_failure_keep_last_good_avatar(self):
        value = (b'png-fixture', 'image/png')
        with mock.patch.object(agent_avatars, '_load', return_value=value) as load, \
                mock.patch.object(agent_avatars.time, 'monotonic', return_value=100):
            self.assertEqual(agent_avatars.avatar('daxiaojie'), value)
            self.assertEqual(agent_avatars.avatar('daxiaojie'), value)
            load.assert_called_once()
        with mock.patch.object(agent_avatars, '_load', side_effect=RuntimeError('private detail')) as load, \
                mock.patch.object(agent_avatars.time, 'monotonic', return_value=4000):
            self.assertEqual(agent_avatars.avatar('daxiaojie'), value)
            self.assertEqual(agent_avatars.avatar('daxiaojie'), value)
            load.assert_called_once()

    def test_avatar_rejects_unexpected_hosts_and_nonimage_content(self):
        for url in ['http://s3-imfile.feishucdn.com/a', 'https://feishucdn.com.attacker.test/a', 'file:///tmp/a']:
            with self.subTest(url=url), self.assertRaises(ValueError):
                agent_avatars._avatar_url(url)
        self.assertEqual(agent_avatars.image_type(b'\x89PNG\r\n\x1a\nfixture'), 'image/png')
        with self.assertRaises(ValueError):
            agent_avatars.image_type(b'<svg onload="bad()"/>')


if __name__ == '__main__':
    unittest.main()
