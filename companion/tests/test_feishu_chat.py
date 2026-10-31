import json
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
        with sqlite3.connect(self.path) as db:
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
        self.assertIn('--markdown',args)
        self.assertIn('在的，我是小鱼。',args)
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
        self.assertIn('--markdown',args)
        self.assertNotIn('--text',args)
        self.assertIn(markdown,args)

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
        self.assertIn('到时间啦：该交房租了',args)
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
        with sqlite3.connect(self.path) as db:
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


if __name__=='__main__':unittest.main()
