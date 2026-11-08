import json
from contextlib import closing
import shlex
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock

sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from companion.feishu_chat import FeishuChatBridge, cli_command, envelope_from
from companion.common import stamp


class FeishuChatTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/'inbox.sqlite3'
        self.pet=Mock()
        self.pet.chat.return_value={'ok':True,'text':'在的，我是小鱼。'}
        self.send=Mock(return_value=subprocess.CompletedProcess([],0,json.dumps({'ok':True,'data':{'message_id':'om_reply'}}),''))
        self.note=Mock()
        self.stop=threading.Event()
        self.config={'enabled':True,'profile':'cli_test','sender_id':'ou_self','chat_id':'oc_fish'}
        self.bridge=FeishuChatBridge(self.pet,self.stop,self.note,self.config,self.path,self.send)
        self.event={'message_id':'om_input','sender_type':'user','sender_id':'ou_self',
            'chat_id':'oc_fish','chat_type':'p2p','message_type':'text','content':'小鱼在吗？'}

    def state(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            return db.execute('SELECT state,response,receipt FROM inbox WHERE message_id=?',('om_input',)).fetchone()

    def test_routes_self_to_native_memory_and_replies_as_pinned_bot(self):
        self.assertTrue(self.bridge.handle(self.event))
        self.pet.chat.assert_called_once_with('小鱼在吗？')
        args=self.send.call_args.args[0]
        if args[0]=='wsl.exe':
            args=shlex.split(args[-1])[1:]
        self.assertIn('cli_test',args)
        self.assertIn('bot',args)
        self.assertIn('om_input',args)
        self.assertIn('interactive',args)
        card=json.loads(args[args.index('--content')+1])
        self.assertEqual(card['body']['elements'][0]['content'],'在的，我是小鱼。')
        self.assertIn('日常聊天',card['body']['elements'][-1]['content'])
        key=args[args.index('--idempotency-key')+1]
        self.assertLessEqual(len(key),50)
        self.assertEqual(self.state(),('replied','在的，我是小鱼。','om_reply'))
        self.note.assert_called_once()

    def test_markdown_reply_preserves_the_generated_text(self):
        markdown='## 结论\n\n- 第一项\n- 第二项'
        self.pet.chat.return_value={'ok':True,'text':markdown}
        self.assertTrue(self.bridge.handle(self.event))
        args=self.send.call_args.args[0]
        if args[0]=='wsl.exe':
            args=shlex.split(args[-1])[1:]
        self.assertIn('interactive',args)
        self.assertNotIn('--text',args)
        card=json.loads(args[args.index('--content')+1])
        self.assertEqual(card['body']['elements'][0]['content'],markdown.replace('## 结论','**结论**'))

    def test_envelope_survives_wsl_warning_on_stderr(self):
        self.assertEqual(envelope_from('', 'w\x00s\x00l\x00: warning\n{"ok":true,"data":{}}'),
                         {'ok':True,'data':{}})
        self.assertEqual(envelope_from('{"ok":true}', 'noise'), {'ok':True})
        with self.assertRaises(RuntimeError):
            envelope_from('', 'w\x00s\x00l\x00: warning only')

    def test_replayed_event_never_regenerates_or_resends(self):
        self.bridge.handle(self.event)
        self.assertFalse(self.bridge.handle(self.event|{'event_id':'new_delivery'}))
        self.pet.chat.assert_called_once()
        self.send.assert_called_once()

    def test_rejects_other_people_chats_and_unknown_chat_types(self):
        for changes in ({'sender_id':'ou_other'},{'chat_id':'oc_other'},{'chat_type':'topic'},
                        {'sender_type':'bot'},{'message_type':'image'},{'message_id':'bad;command'},
                        {'content':''},{'content':None}):
            self.assertFalse(self.bridge.handle(self.event|changes))
        self.pet.chat.assert_not_called()
        self.send.assert_not_called()

    def test_dedicated_group_strips_the_bot_mention_before_the_model(self):
        event=self.event|{'chat_type':'group','content':'@_user_1 小鱼在吗？',
            'mentions':[{'key':'@_user_1','name':'通用消息通知','id':'ou_bot'}]}
        self.assertTrue(self.bridge.handle(event))
        self.pet.chat.assert_called_once_with('小鱼在吗？')
        self.assertEqual(self.state()[0],'replied')

    def test_group_message_with_only_a_mention_is_ignored(self):
        self.assertFalse(self.bridge.handle(self.event|{'chat_type':'group','content':'@_user_1',
            'mentions':[{'key':'@_user_1','name':'通用消息通知','id':'ou_bot'}]}))
        self.pet.chat.assert_not_called()

    def test_first_p2p_message_binds_chat_and_sender(self):
        config_path=Path(self.tmp.name)/'feishu-chat.json'
        config={'enabled':True,'profile':'cli_test','sender_id':'','chat_id':''}
        bridge=FeishuChatBridge(self.pet,self.stop,self.note,config,self.path,self.send,config_path)
        self.assertTrue(bridge.handle(self.event))
        saved=json.loads(config_path.read_text(encoding='utf-8'))
        self.assertEqual(saved['chat_id'],'oc_fish')
        self.assertEqual(saved['sender_id'],'ou_self')
        self.assertFalse(bridge.handle(self.event|{'chat_id':'oc_other','message_id':'om_other'}))
        self.pet.chat.assert_called_once()

    def test_group_never_bootstraps_an_empty_config(self):
        config={'enabled':True,'profile':'cli_test','sender_id':'','chat_id':''}
        bridge=FeishuChatBridge(self.pet,self.stop,self.note,config,self.path,self.send,
                                Path(self.tmp.name)/'never.json')
        self.assertFalse(bridge.handle(self.event|{'chat_type':'group'}))
        self.pet.chat.assert_not_called()

    def test_reply_sends_the_same_meme_as_an_image(self):
        memes=Path(self.tmp.name)/'memes';memes.mkdir();(memes/'可爱.png').write_bytes(b'png')
        self.pet.chat.return_value={'ok':True,'text':'给你～','image':'可爱'}
        self.bridge.meme_dirs=lambda:[memes]
        self.assertTrue(self.bridge.handle(self.event))
        self.assertEqual(self.send.call_count,2)
        image_args=self.send.call_args_list[1].args[0]
        if image_args[0]=='wsl.exe':
            image_args=shlex.split(image_args[-1])[1:]
        self.assertIn('--image',image_args)
        self.assertIn('./可爱.png',image_args)
        self.assertEqual(self.send.call_args_list[1].kwargs['cwd'],str(memes))
        self.assertEqual(self.state()[0],'replied')

    def test_unknown_meme_name_is_not_sent(self):
        self.pet.chat.return_value={'ok':True,'text':'给你～','image':'../secret.png'}
        self.assertEqual(self.bridge.handle(self.event),True)
        self.assertEqual(self.send.call_count,1)

    def test_proactive_event_is_pushed_to_the_bound_chat(self):
        self.assertTrue(self.bridge.notify('到时间啦：该交房租了','evt-1'))
        args=self.send.call_args.args[0]
        if args[0]=='wsl.exe':
            args=shlex.split(args[-1])[1:]
        self.assertIn('+messages-send',args)
        self.assertIn('oc_fish',args)
        card=json.loads(args[args.index('--content')+1])
        self.assertEqual(card['body']['elements'][0]['content'],'到时间啦：该交房租了')
        key=args[args.index('--idempotency-key')+1]
        self.assertLessEqual(len(key),50)

    def test_proactive_event_is_not_sent_before_a_chat_is_bound(self):
        config={'enabled':True,'profile':'cli_test','sender_id':'','chat_id':''}
        bridge=FeishuChatBridge(self.pet,self.stop,self.note,config,self.path,self.send)
        self.assertFalse(bridge.notify('提醒','evt'))
        self.send.assert_not_called()

    def test_post_is_already_decoded_by_cli(self):
        self.bridge.handle(self.event|{'message_type':'post','content':'直接读文字，不要再解 JSON'})
        self.pet.chat.assert_called_once_with('直接读文字，不要再解 JSON')

    def test_uncertain_send_retains_answer_without_model_retry(self):
        self.send.side_effect=subprocess.TimeoutExpired('cli',45)
        self.bridge.handle(self.event)
        self.assertEqual(self.state()[:2],('reply_unknown','在的，我是小鱼。'))
        self.bridge.handle(self.event)
        self.pet.chat.assert_called_once()
        self.assertEqual(self.bridge.health()['last_error'],'SendError')

    def test_missing_message_receipt_is_not_success(self):
        self.send.return_value=subprocess.CompletedProcess([],0,'{"ok":true,"data":{}}','')
        self.bridge.handle(self.event)
        self.assertEqual(self.state()[0],'reply_unknown')

    def test_restart_does_not_repeat_ambiguous_model_operation(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO inbox(message_id,state) VALUES('om_input','processing')")
        bridge=FeishuChatBridge(self.pet,self.stop,self.note,self.config,self.path,self.send)
        self.assertFalse(bridge.handle(self.event))
        self.assertEqual(self.state()[0],'unknown')
        self.pet.chat.assert_not_called()

    def test_long_input_replies_with_limit_without_calling_model(self):
        self.bridge.handle(self.event|{'content':'长'*2001})
        self.pet.chat.assert_not_called()
        self.assertIn('2000',self.state()[1])

    def test_model_failure_is_explicit_and_not_claimed_successful(self):
        self.pet.chat.side_effect=RuntimeError('private upstream details')
        self.bridge.handle(self.event)
        self.assertIn('没能完成回复',self.state()[1])
        self.assertNotIn('private',self.state()[1])

    def test_disabled_or_stopped_bridge_does_not_process(self):
        self.stop.set()
        self.assertFalse(self.bridge.handle(self.event))
        self.pet.chat.assert_not_called()
        disabled=FeishuChatBridge(self.pet,threading.Event(),self.note,{'enabled':False},self.path,self.send)
        self.assertFalse(disabled.handle(self.event))

    def register(self, kind='reminder', message_id='om_card', **extra):
        self.bridge.routes.register(message_id, 'oc_fish', {'kind':kind,'text':'卡片原文','title':'交表',**extra})

    def test_notification_reply_and_followup_never_call_native_chat(self):
        self.register()
        isolated=Mock(return_value={'text':'这次提醒的独立回复'})
        self.bridge.isolated_chat=isolated
        self.assertTrue(self.bridge.handle(self.event|{'reply_to':'om_card','content':'完成了\n补充说明'}))
        self.pet.chat.assert_not_called()
        self.assertEqual(isolated.call_args.args[1],'完成了\n补充说明')
        args=self.send.call_args.args[0]
        if args[0]=='wsl.exe':
            args=shlex.split(args[-1])[1:]
        self.assertIn('--reply-in-thread',args)
        # Both CLI's reply_to and the raw API's parent_id are supported.
        self.bridge.handle(self.event|{'message_id':'om_followup','parent_id':'om_reply','root_id':'om_card'})
        self.assertEqual(isolated.call_count,2)
        self.assertEqual(isolated.call_args.args[0]['root_id'],'om_card')
        self.pet.chat.assert_not_called()

    def test_direct_parent_takes_precedence_over_another_root(self):
        self.register(message_id='om_first',task_id='task1')
        self.register(message_id='om_second',task_id='task2')
        self.bridge.isolated_chat=Mock(return_value={'text':'收到'})
        self.bridge.handle(self.event|{'reply_to':'om_second','root_id':'om_first'})
        self.assertEqual(self.bridge.isolated_chat.call_args.args[0]['task_id'],'task2')

    def test_proactive_quote_explicitly_brings_seed_into_daily_chat(self):
        self.register(kind='proactive')
        self.bridge.handle(self.event|{'reply_to':'om_card','content':'接着聊'})
        self.assertIn('卡片原文',self.pet.chat.call_args.args[0])
        self.assertIn('接着聊',self.pet.chat.call_args.args[0])
        self.assertEqual(self.bridge.routes.find(['om_reply'],'oc_fish')['kind'],'direct')

    def test_unknown_reference_does_not_leak_into_daily_context(self):
        self.bridge.handle(self.event|{'reply_to':'om_unknown'})
        self.pet.chat.assert_not_called()
        self.assertIn('尚未关联',self.state()[1])

    def test_explicit_outgoing_note_is_not_mistaken_for_daily_chat(self):
        self.register(kind='direct',card_type='feedback')
        self.bridge.isolated_chat=Mock(return_value={'text':'通知问答'})
        self.bridge.handle(self.event|{'reply_to':'om_card'})
        self.bridge.isolated_chat.assert_called_once()
        self.pet.chat.assert_not_called()

    def test_judge_answer_acknowledgement_keeps_routing_without_repeating_the_question(self):
        self.register(kind='feedback', card_type='judge', task_id='task1', run_id='auto:turn1',
                      judge_question_id='question1', judge_question='旧问题内容',
                      judge_options=['A选项', 'B选项'], judge_recommendation='旧建议', status='waiting_user')
        self.bridge.isolated_chat=Mock(return_value={'text':'回答已交给评判者。'})
        self.bridge.handle(self.event|{'reply_to':'om_card','content':'选 B'})
        args=self.send.call_args.args[0]
        if args[0]=='wsl.exe':args=shlex.split(args[-1])[1:]
        card=json.loads(args[args.index('--content')+1])
        text=json.dumps(card,ensure_ascii=False)
        self.assertIn('回答已交给评判者',text)
        self.assertIn('已收到回答',text)
        self.assertNotIn('旧问题内容',text)
        self.assertNotIn('等你回答',text)
        saved=self.bridge.routes.find(['om_reply'],'oc_fish')
        self.assertEqual(saved['judge_question_id'],'question1')
        self.pet.chat.assert_not_called()

    def test_routes_survive_restart_and_cannot_cross_chats(self):
        self.register()
        restarted=FeishuChatBridge(self.pet,self.stop,self.note,self.config,self.path,self.send,
                                  isolated_chat=Mock(return_value={'text':'独立回复'}))
        self.assertIsNone(restarted.routes.find(['om_card'],'oc_other'))
        self.assertTrue(restarted.handle(self.event|{'reply_to':'om_card'}))
        restarted.isolated_chat.assert_called_once()
        self.pet.chat.assert_not_called()

    def test_failed_isolated_model_keeps_raw_reply_without_chat_fallback(self):
        self.register()
        self.bridge.isolated_chat=Mock(side_effect=RuntimeError('private'))
        self.bridge.handle(self.event|{'reply_to':'om_card','content':'不要修改正式结论'})
        self.pet.chat.assert_not_called()
        self.assertIn('原话已保存',self.state()[1])
        with closing(sqlite3.connect(self.path)) as db, db:
            self.assertEqual(db.execute('SELECT text FROM card_replies').fetchone()[0],'不要修改正式结论')

    def test_retired_form_events_do_not_invoke_a_model(self):
        event={'type':'card.action.trigger','action_tag':'button','action_name':'fish_submit',
               'operator_id':'ou_self','message_id':'om_card','form_value':{'fish_reply':'回答'}}
        self.assertFalse(self.bridge.handle(event))
        self.pet.chat.assert_not_called()

    def callback(self, **changes):
        return {'type':'card.action.trigger','event_id':'evt-check-1','operator_id':'ou_self',
                'chat_id':'oc_fish','message_id':'om_card','action_tag':'button',
                'action_value':json.dumps({'action':'fish_test_callback'}),**changes}

    def test_callback_updates_the_registered_sample_without_chat_or_reply_binding(self):
        self.register(callback_probe=True)
        self.assertTrue(self.bridge.handle(self.callback()))
        args=self.send.call_args.args[0]
        if args[0]=='wsl.exe':args=shlex.split(args[-1])[1:]
        self.assertIn('PATCH',args)
        self.assertIn('/open-apis/im/v1/messages/om_card',args)
        card=json.loads(json.loads(self.send.call_args.kwargs['input'])['content'])
        self.assertIn('回调已验证',json.dumps(card,ensure_ascii=False))
        self.assertEqual(self.bridge.health()['card_actions']['verified'],1)
        self.pet.chat.assert_not_called()
        self.note.assert_not_called()
        # A later unquoted sentence is still ordinary daily chat.
        self.bridge.handle(self.event)
        self.pet.chat.assert_called_once_with('小鱼在吗？')

    def test_callback_replay_and_double_click_do_not_repeat_updates(self):
        self.register(callback_probe=True)
        self.assertTrue(self.bridge.handle(self.callback()))
        self.assertFalse(self.bridge.handle(self.callback()))
        self.assertFalse(self.bridge.handle(self.callback(event_id='evt-check-2')))
        self.assertEqual(self.send.call_count,1)
        restarted=FeishuChatBridge(self.pet,self.stop,self.note,self.config,self.path,self.send)
        self.assertFalse(restarted.handle(self.callback()))

    def test_callback_rejects_wrong_actor_chat_action_and_unregistered_message(self):
        self.register(callback_probe=True)
        for change in ({'operator_id':'ou_other'},{'chat_id':'oc_other'},{'message_id':'om_unknown'},
                       {'event_id':''},{'action_tag':'input'},{'action_value':'not json'},
                       {'action_value':{'action':'fish_select_reply'}}):
            self.assertFalse(self.bridge.handle(self.callback(**change)))
        self.send.assert_not_called()
        self.pet.chat.assert_not_called()

    def test_callbacks_cannot_edit_ordinary_cards(self):
        self.register()
        self.assertFalse(self.bridge.handle(self.callback()))
        self.send.assert_not_called()

    def test_failed_callback_update_is_reported_and_can_retry_with_a_new_click(self):
        self.register(callback_probe=True)
        self.send.side_effect=[subprocess.CompletedProcess([],1,'{"ok":false}',''),
                               subprocess.CompletedProcess([],0,'{"ok":true,"data":{}}','')]
        self.assertTrue(self.bridge.handle(self.callback()))
        self.assertEqual(self.bridge.health()['card_actions']['verified'],0)
        self.assertEqual(self.bridge.health()['card_actions']['last_error'],'SendError')
        self.assertFalse(self.bridge.handle(self.callback()))
        self.assertTrue(self.bridge.handle(self.callback(event_id='evt-retry')))
        self.assertEqual(self.bridge.health()['card_actions']['verified'],1)

    def test_acknowledgement_card_uses_the_task_scope_and_accepted_state(self):
        self.bridge.recent_actions = lambda since: [
            {'card_type': 'query', 'id': 'task1', 'title': '德邦基金校招', 'action': 'query'}]
        self.assertTrue(self.bridge.handle(self.event))
        args = self.send.call_args.args[0]
        if args[0] == 'wsl.exe':
            args = shlex.split(args[-1])[1:]
        card = json.loads(args[args.index('--content') + 1])
        self.assertIn('查询', card['header']['title']['content'])
        self.assertIn('已受理', json.dumps(card, ensure_ascii=False))
        self.assertIn('独立问答', card['body']['elements'][-1]['content'])
        self.assertNotIn('日常聊天', json.dumps(card, ensure_ascii=False))

    def progress_event(self, value):
        return {'type': 'card.action.trigger', 'event_id': 'evt-progress-1',
                'operator_id': 'ou_self', 'chat_id': 'oc_fish', 'message_id': 'om_progress',
                'action_tag': 'button', 'action_value': json.dumps(value)}

    def test_progress_callback_expands_pages_and_collapses_in_place(self):
        self.bridge.routes.insert_progress('om_progress', 'work:one', 'oc_fish',
                                           '德邦基金校招', '小鱼', stamp())
        self.bridge.routes.update_progress('om_progress', entries=json.dumps(
            [{'title': '步骤 ' + str(i), 'status': 'completed', 'kind': 'tool_result', 'detail': ''}
             for i in range(10)]))
        self.assertTrue(self.bridge.handle(self.progress_event(
            {'action': 'progress:expand', 'run_key': 'work:one'})))
        args = self.send.call_args.args[0]
        if args[0] == 'wsl.exe':
            args = shlex.split(args[-1])[1:]
        self.assertIn('PATCH', args)
        card = json.loads(json.loads(self.send.call_args.kwargs['input'])['content'])
        self.assertIn('收起执行详情', json.dumps(card, ensure_ascii=False))
        self.assertIn('第 1/2 页', json.dumps(card, ensure_ascii=False))
        self.assertTrue(self.bridge.handle(self.progress_event(
            {'action': 'progress:page', 'run_key': 'work:one', 'page': 1})))
        card = json.loads(json.loads(self.send.call_args.kwargs['input'])['content'])
        self.assertIn('第 2/2 页', json.dumps(card, ensure_ascii=False))
        self.assertTrue(self.bridge.handle(self.progress_event(
            {'action': 'progress:collapse', 'run_key': 'work:one'})))
        card = json.loads(json.loads(self.send.call_args.kwargs['input'])['content'])
        self.assertIn('展开执行详情', json.dumps(card, ensure_ascii=False))
        self.assertEqual(self.bridge.health()['card_actions']['last_error'], '')
        self.pet.chat.assert_not_called()

    def test_progress_callback_cannot_touch_another_chat_or_unknown_message(self):
        self.bridge.routes.insert_progress('om_progress', 'work:one', 'oc_fish',
                                           '德邦基金校招', '小鱼', stamp())
        self.send.reset_mock()
        self.assertFalse(self.bridge.handle(self.progress_event(
            {'action': 'progress:expand', 'run_key': 'work:one'}) | {'chat_id': 'oc_other'}))
        self.assertFalse(self.bridge.handle(self.progress_event(
            {'action': 'progress:expand', 'run_key': 'work:one'}) | {'message_id': 'om_unknown'}))
        self.send.assert_not_called()

    def test_sample_reply_does_not_make_the_model_answer_a_new_callback_probe(self):
        self.register(callback_probe=True)
        self.bridge.isolated_chat=Mock(return_value={'text':'独立答复'})
        self.bridge.handle(self.event|{'reply_to':'om_card'})
        args=self.send.call_args.args[0]
        if args[0]=='wsl.exe':args=shlex.split(args[-1])[1:]
        self.assertNotIn('fish_test_callback',args[args.index('--content')+1])


if __name__=='__main__':unittest.main()
