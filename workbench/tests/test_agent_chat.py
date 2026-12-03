"""Web agent chat: card normalization, session listing, message fetching and sending."""
import json
import shlex
import subprocess
import sys
import tempfile
import http.client
import threading
from concurrent.futures import ThreadPoolExecutor
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app import agent_cards, agent_chat, agent_avatars, reply_footer


def completed(payload, code=0):
    return subprocess.CompletedProcess([], code, json.dumps(payload), "")


def lark_args(argv):
    if argv[0].lower().endswith('wsl.exe'):
        command = shlex.split(argv[-1])
        return command[command.index('exec') + 1:]
    return argv


def upload_cwd(argv, kwargs, home):
    if 'cwd' in kwargs:
        return Path(kwargs['cwd'])
    command = shlex.split(argv[-1])
    return Path(home) / command[command.index('cd') + 1].rsplit('/', 1)[-1]


class Recorder:
    def __init__(self, payload, code=0):
        self.payload = payload
        self.code = code
        self.calls = []

    def __call__(self, argv, **kwargs):
        self.calls.append(lark_args(argv))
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
    def test_raw_card_link_preserves_chart_reference(self):
        url = 'https://work.example.test/artifacts/' + 'a' * 32
        raw = {'body': {'tag': 'body', 'property': {'elements': [
            {'tag': 'markdown', 'property': {'elements': [
                {'tag': 'plain_text', 'property': {'content': '投递情况'}},
                {'tag': 'br'},
                {'tag': 'link', 'property': {'content': '投递状态分布', 'url': {'url': url}}},
                {'tag': 'br'},
                {'tag': 'plain_text', 'property': {'content': '继续分析'}}]}}]}}}
        card = agent_cards.normalize_card({'json_card': json.dumps(raw), 'card_schema': 2})
        self.assertEqual(card['markdown'], '投递情况\n[投递状态分布](<' + url + '>)\n继续分析')

    def test_card_link_escapes_markdown_and_rejects_unsafe_urls(self):
        text = agent_cards._inline([
            {'tag': 'link', 'property': {'content': '结果[一]<b>', 'url': 'https://example.test/a(b)?q=a b'}},
            {'tag': 'link', 'property': {'content': '危险链接', 'url': {'url': 'javascript:alert(1)'}}},
            {'tag': 'link', 'property': {'content': '无地址'}}])
        self.assertIn('[结果\\[一\\]&lt;b&gt;](<https://example.test/a(b)?q=a%20b>)', text)
        self.assertIn('危险链接无地址', text)
        self.assertNotIn('javascript:', text)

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
        photo = agent_cards.normalize_message(dict(text_item, msg_type='image',
                                                   body={'content': json.dumps({'image_key': 'img_v3_abc'})}))
        self.assertEqual((photo['type'], photo['images']), ('text', ['img_v3_abc']))
        post = {'zh_cn': {'title': '', 'content': [[{'tag': 'text', 'text': '看这张'}],
                                                    [{'tag': 'img', 'image_key': 'img_v3_def'}]]}}
        captioned = agent_cards.normalize_message(dict(text_item, msg_type='post',
                                                       body={'content': json.dumps(post)}))
        self.assertEqual((captioned['type'], captioned['text'], captioned['images']),
                         ('text', '看这张', ['img_v3_def']))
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

    def test_send_images_uploads_then_posts(self):
        png = b'\x89PNG\r\n\x1a\n' + b'0' * 20
        calls = []

        def run(argv, **kwargs):
            folder = upload_cwd(argv, kwargs, home) if '--file' in lark_args(argv) else None
            argv = lark_args(argv)
            calls.append((argv, kwargs))
            if 'images' in argv:
                self.assertTrue((folder / argv[argv.index('--file') + 1]).is_file())
                return completed({'ok': True, 'data': {'image_key': 'img_v3_%d' % len(calls)}})
            return completed({'ok': True, 'data': {'message_id': 'om_p1'}})

        with tempfile.TemporaryDirectory() as home, mock.patch.object(agent_chat, '_uploads', return_value=Path(home)):
            result = agent_chat.send('daxiaojie', '看看这个', run=run, images=[png, png])
            self.assertEqual(list(Path(home).iterdir()), [])  # temporary uploads removed
        self.assertEqual(len(calls), 3)
        argv = calls[2][0]
        content = json.loads(argv[argv.index('--content') + 1])
        self.assertEqual(argv[argv.index('--msg-type') + 1], 'post')
        self.assertEqual(content['zh_cn']['content'], [[{'tag': 'text', 'text': '看看这个'}],
            [{'tag': 'img', 'image_key': 'img_v3_1'}], [{'tag': 'img', 'image_key': 'img_v3_2'}]])
        self.assertEqual(result['message']['images'], ['img_v3_1', 'img_v3_2'])
        self.assertEqual(result['message']['text'], '看看这个')

    def test_send_rejects_bad_images(self):
        with self.assertRaises(ValueError):
            agent_chat.send('bailong', '', images=[b'not an image'])
        with self.assertRaises(ValueError):
            agent_chat.send('bailong', 'x', images=[b'\xff\xd8\xff'] * 5)
        with self.assertRaises(ValueError):
            agent_chat.send('bailong', '', images=[])

    def test_image_download_is_cached(self):
        png = b'\x89PNG\r\n\x1a\n' + b'1' * 20
        calls = []

        def run(argv, **kwargs):
            calls.append(argv)
            (upload_cwd(argv, kwargs, home) / 'image.png').write_bytes(png)
            return completed({'ok': True, 'data': {}})

        with tempfile.TemporaryDirectory() as home, mock.patch.object(agent_chat, '_uploads', return_value=Path(home)):
            self.assertEqual(agent_chat.image('bailong', 'om_abcd', 'img_v3_x1', run=run), (png, 'image/png'))
            self.assertEqual(agent_chat.image('bailong', 'om_abcd', 'img_v3_x1', run=run), (png, 'image/png'))
            with self.assertRaises(ValueError):
                agent_chat.image('bailong', 'om_abcd', '../etc', run=run)
        self.assertEqual(len(calls), 1)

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


class AgentQuotaTests(unittest.TestCase):
    def setUp(self):
        agent_chat._quota_cache.clear()

    def fake(self, stdout, code=0):
        calls = []

        def run(argv, **kwargs):
            calls.append((argv, kwargs))
            return subprocess.CompletedProcess([], code, stdout, '')
        return run, calls

    def test_quota_parses_groups_and_caches(self):
        stdout = json.dumps({'command': {'name': 'usage', 'data': {'groups': [
            {'name': 'Gemini Models',
             'description': 'Models within this group: Gemini 4 Hydrogen, Gemini 3.8 Flash',
             'buckets': [{'id': 'gemini-weekly', 'name': 'Weekly Limit Remaining', 'window': 'weekly',
                          'remaining_fraction': 0.6729071736335754,
                          'reset_time': '2026-12-07T07:06:00Z'}]},
            {'name': 'Claude and GPT models', 'buckets': [
                {'id': '3p-weekly', 'name': 'Weekly Limit Remaining', 'window': 'weekly',
                 'remaining_fraction': 1, 'reset_time': '1970-01-01T00:00:00Z'}]}]}}})
        run, calls = self.fake(stdout)
        with mock.patch.object(agent_chat, 'agent', return_value={'name': '哈基米', 'history': 'antigravity'}):
            first = agent_chat.quota('hakimi', run=run)
            second = agent_chat.quota('hakimi', run=run)
        self.assertTrue(first['supported'])
        self.assertEqual(first['groups'][0]['name'], 'Gemini Models')
        self.assertAlmostEqual(first['groups'][0]['buckets'][0]['remaining'], 0.6729071736335754)
        self.assertTrue(second['cached'])
        self.assertEqual(len(calls), 1)
        self.assertIn('antigravity_cli.sh', calls[0][0][-1])
        self.assertEqual(calls[0][1]['timeout'], 25)

    def test_quota_text_fallback(self):
        stdout = 'Gemini Models\tWeekly Limit Remaining\t67%\t2026-12-07T07:06:00Z\n'
        run, _ = self.fake(stdout)
        with mock.patch.object(agent_chat, 'agent', return_value={'name': '哈基米', 'history': 'antigravity'}):
            result = agent_chat.quota('hakimi', run=run)
        self.assertEqual(result['groups'][0]['buckets'][0]['remaining'], 0.67)

    def test_quota_failure_is_short_cached(self):
        run, calls = self.fake('', code=1)
        with mock.patch.object(agent_chat, 'agent', return_value={'name': '哈基米', 'history': 'antigravity'}):
            first = agent_chat.quota('hakimi', run=run)
            second = agent_chat.quota('hakimi', run=run)
        self.assertIn('error', first)
        self.assertTrue(second['cached'])
        self.assertEqual(len(calls), 1)

    def test_quota_unsupported_agent(self):
        with mock.patch.object(agent_chat, 'agent', return_value={'name': '大小姐', 'history': 'claude'}):
            self.assertFalse(agent_chat.quota('daxiaojie')['supported'])


class ReplyFooterTests(unittest.TestCase):
    def test_lines_per_agent(self):
        self.assertEqual(reply_footer.lines('daxiaojie', '226s'),
                         ['DeepSeek V4.1 Flash（国内） · 高 · 226s', '项目 dafeiyu', r'F:\dafeiyu'])
        self.assertEqual(reply_footer.lines('hakimi', '56s')[0],
                         'Gemini 4 Hydrogen (Medium) · 中 · 56s')
        self.assertEqual(reply_footer.lines('nobody'), [])

    def test_antigravity_footer_uses_progress_duration(self):
        rows = [{'sender': 'user', 'type': 'text', 'text': 'hi'},
                {'sender': 'bot', 'type': 'card', 'card': {'markdown': '20 条过程记录 · 用时 56s'}},
                {'sender': 'bot', 'type': 'card', 'card': {'markdown': 'result'}}]
        agent_chat._attach_antigravity_footer(rows)
        self.assertEqual(rows[2]['footer'][0], 'Gemini 4 Hydrogen (Medium) · 中 · 56s')
        self.assertNotIn('footer', rows[0])
        self.assertNotIn('footer', rows[1])


class TextInboxTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.config = Path(temporary.name) / 'chat.json'
        patch = mock.patch.object(agent_chat, 'INBOX_CONFIG', self.config)
        patch.start()
        self.addCleanup(patch.stop)
        agent_chat._cache.clear()

    def configure(self):
        self.config.write_text(json.dumps({'chat_id': 'oc_textbox', 'app_id': 'cli_textbox',
                                          'secret': 'must-never-be-returned'}))

    def test_only_configured_inbox_is_advertised(self):
        self.assertNotIn('inbox', {row['id'] for row in agent_chat.list_agents()})
        self.configure()
        info = agent_chat.list_agents()[-1]
        self.assertEqual(info, {'id': 'inbox', 'name': '文本箱', 'text_only': True,
                                'avatar_url': '/inbox-avatar.png'})
        self.config.write_text('{"chat_id":"../../arbitrary"}')
        with self.assertRaises(ValueError):
            agent_chat.state('inbox')

    def test_state_never_opens_an_agent_session(self):
        self.configure()
        with mock.patch.object(agent_chat, '_read_store') as store:
            state = agent_chat.state('inbox', title_lookup=mock.Mock(side_effect=AssertionError))
        store.assert_not_called()
        self.assertTrue(state['text_only'])
        self.assertTrue(state['available'])
        self.assertEqual(state['sessions'], [])
        self.assertIn('oc_textbox', state['open_url'])
        self.assertNotIn('secret', state)

    def test_long_text_and_commands_are_read_as_literal_text(self):
        self.configure()
        text = '\n  /new\n    <script>alert(1)</script>\n' + '长文字🙂\n' * 3000
        run = Recorder({'ok': True, 'data': {'items': [{
            'message_id': 'om_inbox', 'msg_type': 'text', 'create_time': '1000',
            'sender': {'sender_type': 'user'}, 'body': {'content': json.dumps({'text': text})}}]}})
        result = agent_chat.messages('inbox', run=run)
        self.assertEqual(result['messages'][0]['text'], text)
        self.assertEqual(len(run.calls), 1)
        argv = run.calls[0]
        self.assertEqual(argv[argv.index('--as') + 1], 'user')
        self.assertEqual(json.loads(argv[argv.index('--params') + 1])['container_id'], 'oc_textbox')

    def test_inbox_sends_literal_long_text_via_stdin_without_an_agent(self):
        self.configure()
        text = '  /new\n' + '长文字🙂\n    保留缩进\n\n' * 700 + '  '
        calls = []
        def run(argv, **kwargs):
            calls.append(lark_args(argv))
            payload = json.loads(kwargs['input'])
            self.assertEqual(payload['receive_id'], 'oc_textbox')
            self.assertEqual(json.loads(payload['content'])['text'], text)
            self.assertNotIn(text, argv)
            return completed({'ok': True, 'data': {'message_id': 'om_literal'}})
        with mock.patch.object(agent_chat, '_read_store') as store:
            result = agent_chat.send('inbox', text, run=run)
        self.assertEqual(result['message']['text'], text)
        self.assertEqual(len(calls), 1)
        self.assertIn('/open-apis/im/v1/messages', calls[0])
        self.assertEqual(calls[0][calls[0].index('--as') + 1], 'user')
        store.assert_not_called()

    def test_inbox_rejects_images_oversized_text_and_agent_operations(self):
        self.configure()
        run = mock.Mock(side_effect=AssertionError('must not call CLI'))
        with self.assertRaises(ValueError):
            agent_chat.send('inbox', '文字', images=[b'photo'], run=run)
        with self.assertRaises(ValueError):
            agent_chat.send('inbox', '中' * 40001, run=run)
        with self.assertRaises(ValueError):
            agent_chat.delete_session('inbox', 's1', '', run=run)
        with self.assertRaises(ValueError):
            agent_chat.image('inbox', 'om_fixture', 'img_fixture', run=run)
        run.assert_not_called()


class AgentChatHttpTests(unittest.TestCase):
    """Exercise the real HTTP authentication boundary without contacting Feishu."""
    def setUp(self):
        from serve import Console
        self.temporary = tempfile.TemporaryDirectory()
        patch = mock.patch.object(agent_chat, 'INBOX_CONFIG', Path(self.temporary.name)/'inbox.json')
        patch.start()
        self.addCleanup(patch.stop)
        hakimi = mock.patch.object(agent_chat, 'HAKIMI_CONFIG', Path(self.temporary.name)/'input-secrets/hakimi/feishu.json')
        hakimi.start()
        self.addCleanup(hakimi.stop)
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

    def test_quota_route_returns_agent_quota(self):
        headers = self.login()
        payload = {'supported': True, 'groups': [{'name': 'Gemini Models', 'buckets': [{'remaining': 0.5}]}]}
        with mock.patch.object(agent_chat, 'quota', return_value=payload) as fetch:
            status, _, body = self.request('GET', '/api/agents/bailong/quota', headers=headers)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), payload)
        fetch.assert_called_once_with('bailong')

    def test_parallel_chat_assets_load_without_refused_connections(self):
        headers = self.login()
        barrier = threading.Barrier(32)
        def fetch(_):
            barrier.wait(timeout=10)
            status, _, body = self.request('GET', '/navigation.js', headers=headers)
            return status == 200 and b'window.WorkbenchNavigation=' in body
        with ThreadPoolExecutor(max_workers=32) as pool:
            self.assertTrue(all(pool.map(fetch, range(32))))

    def test_inbox_requires_login_and_never_uses_agent_events(self):
        agent_chat.INBOX_CONFIG.write_text('{"chat_id":"oc_textbox"}')
        self.assertEqual(self.request('GET', '/api/agents/inbox/messages')[0], 401)
        headers = self.login()
        with mock.patch.object(agent_chat, 'messages', return_value={'messages': []}) as fetch, \
                mock.patch.object(self.server, 'agent_events') as events:
            status, _, body = self.request('GET', '/api/agents/inbox/messages', headers=headers)
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body), {'messages': [], 'cursor': 0})
            fetch.assert_called_once_with('inbox', limit=50)
            self.assertEqual(self.request('GET', '/api/agents/inbox/events', headers=headers)[0], 404)
            self.assertEqual(self.request('GET', '/api/agents/inbox/avatar', headers=headers)[0], 404)
            events.assert_not_called()
        headers |= {'Content-Type': 'application/json', 'Origin': 'https://work.example.com',
                    'X-Reminder-Token': self.server.token}
        with mock.patch.object(agent_chat, '_cli') as cli:
            self.assertEqual(self.request('POST', '/api/agents/inbox/send', '{"text":" "}', headers)[0], 400)
            cli.assert_not_called()
        with mock.patch.object(agent_chat, '_cli', return_value=completed({'ok': True, 'data': {'message_id': 'om_sent'}})) as cli:
            status, _, body = self.request('POST', '/api/agents/inbox/send', '{"text":"  /new\\n  "}', headers)
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body)['message']['text'], '  /new\n  ')
            self.assertIn('input_text', cli.call_args.kwargs)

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
        self.assertEqual([row['id'] for row in json.loads(body)['agents']], ['daxiaojie'])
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
            send.assert_called_once_with('bailong', 'remote fixture', images=None)

    def test_unconfigured_host_is_rejected_even_with_session(self):
        with mock.patch.object(agent_chat, 'list_agents') as listing:
            headers = self.login() | {'Host':'other.example.com'}
            self.assertEqual(self.request('GET', '/api/agents', headers=headers)[0], 403)
            listing.assert_not_called()


class AgentAvatarTests(unittest.TestCase):
    def setUp(self):
        agent_avatars._cache.clear()
        agent_avatars._retry_at.clear()
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        patcher = mock.patch.object(agent_avatars, 'CACHE_DIR', Path(self.directory.name))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_restart_and_network_failure_keep_the_last_saved_avatar(self):
        value = (b'\x89PNG\r\n\x1a\nfixture', 'image/png')
        with mock.patch.object(agent_avatars, '_load', return_value=value):
            self.assertEqual(agent_avatars.avatar('daxiaojie'), value)
        agent_avatars._cache.clear()  # The next process has no in-memory avatar.
        with mock.patch.object(agent_avatars, '_load', side_effect=RuntimeError('offline')):
            self.assertEqual(agent_avatars.avatar('daxiaojie'), value)

    def test_invalid_saved_avatar_is_not_served(self):
        (agent_avatars.CACHE_DIR / 'daxiaojie').write_bytes(b'<svg onload="bad()"/>')
        with mock.patch.object(agent_avatars, '_load', side_effect=RuntimeError('offline')):
            with self.assertRaisesRegex(RuntimeError, '头像暂不可用'):
                agent_avatars.avatar('daxiaojie')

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
