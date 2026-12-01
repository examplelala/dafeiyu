"""The shared channel is the only egress; these tests guard its contract."""
import json
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from core.channels import SendError
from core.channels import feishu


def completed(payload, code=0):
    return subprocess.CompletedProcess([], code, json.dumps(payload), "")


CONFIG = {"enabled": True, "profile": "xiaoyu", "chat_id": "oc_test", "sender_id": "ou_me"}


class Recorder:
    def __init__(self, payload=None, code=0):
        self.payload = payload if payload is not None else {"ok": True, "data": {"message_id": "om_1"}}
        self.code = code
        self.argv = None
        self.input = None

    def __call__(self, argv, **kwargs):
        self.argv = shlex.split(argv[-1])[1:] if argv[0] == 'wsl.exe' else argv
        self.input = kwargs.get('input')
        return completed(self.payload, self.code)


class FeishuChannelTests(unittest.TestCase):
    def test_card_delivery_registers_the_receipt_and_exact_scope(self):
        with tempfile.TemporaryDirectory() as temporary:
            config=dict(CONFIG,route_path=Path(temporary)/'routes.sqlite3')
            run=Recorder()
            receipt=feishu.send_card('提醒正文','card1',metadata={'kind':'reminder','title':'交表'},run=run,config=config)
            card=json.loads(run.argv[run.argv.index('--content')+1])
            self.assertEqual(card['schema'],'2.0')
            self.assertIn('提醒',card['header']['title']['content'])
            self.assertIn('独立事项',card['body']['elements'][-1]['content'])
            route=feishu.thread_store(config).find([receipt.message_id],'oc_test')
            self.assertEqual(route['kind'],'reminder')
            self.assertEqual(route['origin_text'],'提醒正文')

    def test_failed_card_send_does_not_create_a_successful_route(self):
        with tempfile.TemporaryDirectory() as temporary:
            config=dict(CONFIG,route_path=Path(temporary)/'routes.sqlite3')
            with self.assertRaises(SendError):
                feishu.send_card('提醒','card1',run=Recorder({'ok':True,'data':{}}),config=config)
            self.assertIsNone(feishu.thread_store(config).find(['om_1'],'oc_test'))

    def test_card_text_cannot_ping_people_through_model_generated_tags(self):
        from core.channels.feishu_cards import build_card
        card=build_card('<at id=all></at>',{'kind':'direct'})
        self.assertNotIn('<at',json.dumps(card))

    def test_card_update_preserves_nested_json_through_stdin(self):
        run=Recorder({'ok':True,'data':{}})
        text='他说“继续”。\n路径 C:\\fish\\notes，代码 `print("你好")`。'
        feishu.update_card('om_card',text,metadata={'kind':'feedback'},run=run,config=CONFIG)
        self.assertEqual(run.argv[run.argv.index('--data')+1],'-')
        card=json.loads(json.loads(run.input)['content'])
        self.assertEqual(card['body']['elements'][0]['content'],text)

    def test_long_card_keeps_all_content_when_details_are_collapsed(self):
        from core.channels.feishu_cards import build_card
        text='这里是结论。\n\n'+'这是详细说明。'*100+'\n\n```python\nprint("保留代码")\n```'
        card=build_card(text,{'kind':'feedback'})
        body=card['body']['elements']
        lead=next(e['content'] for e in body if e.get('element_id')=='main_text')
        detail=next(e['elements'][0]['content'] for e in body if e['tag']=='collapsible_panel')
        self.assertEqual(lead+'\n\n'+detail,text)

    def test_compact_card_has_no_callback_controls_or_repeated_context(self):
        from core.channels.feishu_cards import build_card
        card=build_card('请确认明天下午是否继续。',{'kind':'feedback','url':'https://work.example.com/'})
        body=card['body']['elements']
        self.assertEqual(len(body),2)
        self.assertNotIn('subtitle',card['header'])
        self.assertIn('独立问答',body[-1]['content'])
        self.assertIn('[查看详情](https://work.example.com/)',body[-1]['content'])
        self.assertNotIn('form',json.dumps(card))
        self.assertNotIn('callback',json.dumps(card))

    def test_long_unbroken_body_does_not_make_a_tall_card_or_lose_content(self):
        from core.channels.feishu_cards import build_card
        text='这是需要完整保留的原始结果。'*100
        card=build_card(text,{'kind':'task'})
        fold=card['body']['elements'][0]
        self.assertFalse(fold['expanded'])
        self.assertEqual(fold['elements'][0]['content'],text)

    def test_phone_navigation_rewrites_local_details_and_never_embeds_credentials(self):
        config={'workbench_url':'https://work.example.com'}
        url=feishu.card_navigation({'url':'http://127.0.0.1:8765/?view=activity&execution=auto:one'},config)
        self.assertEqual(url,'https://work.example.com/?view=activity&execution=auto:one')
        self.assertEqual(feishu.card_navigation({'url':'https://user:secret@example.com'},config),'')
        self.assertEqual(feishu.card_navigation({'url':'http://127.0.0.1:8765/'},{'workbench_url':''}),'')

    def test_completed_batch_is_not_presented_as_objective_accepted(self):
        from core.channels.feishu_cards import build_card
        card=build_card('本轮结果已保存',{'card_type':'task','status':'completed'})
        labels=[tag['text']['content'] for tag in card['header']['text_tag_list']]
        self.assertIn('本批结束',labels)
        self.assertNotIn('验收通过',json.dumps(card,ensure_ascii=False))

    def test_send_text_targets_the_bound_chat(self):
        run = Recorder()
        receipt = feishu.send_text("到点啦", "abc", run=run, config=CONFIG)
        self.assertEqual(receipt.channel, "feishu")
        self.assertEqual(receipt.message_id, "om_1")
        self.assertIn("+messages-send", run.argv)
        self.assertIn("oc_test", run.argv)
        self.assertIn("xiaoyu", run.argv)
        key = run.argv[run.argv.index("--idempotency-key") + 1]
        self.assertLessEqual(len(key), 50)

    def test_reply_targets_the_message(self):
        run = Recorder()
        feishu.reply_text("om_in", "你好", "k", run=run, config=CONFIG)
        self.assertIn("+messages-reply", run.argv)
        self.assertIn("om_in", run.argv)
        self.assertIn("--text", run.argv)

    def test_markdown_reply_uses_post_conversion_flag(self):
        run = Recorder()
        feishu.reply_markdown("om_in", "## 结论\n\n- 已完成", "k", run=run, config=CONFIG)
        self.assertIn("+messages-reply", run.argv)
        self.assertIn("--markdown", run.argv)
        self.assertNotIn("--text", run.argv)

    def test_rejected_envelope_is_uncertain(self):
        run = Recorder({"ok": False, "error": {"type": "api", "message": "boom"}}, code=1)
        with self.assertRaises(SendError) as caught:
            feishu.send_text("x", "k", run=run, config=CONFIG)
        self.assertTrue(caught.exception.uncertain)

    def test_oauth_connection_failure_before_send_is_retryable(self):
        error={'ok':False,'error':{'type':'network','subtype':'timeout',
            'message':'API call failed: Post "https://accounts.feishu.cn/oauth/v3/token": dial tcp: lookup accounts.feishu.cn: i/o timeout'}}
        with self.assertRaises(SendError) as caught:
            feishu.send_text('fixture','same-key',run=Recorder(error,code=1),config=CONFIG)
        self.assertFalse(caught.exception.uncertain)
        self.assertIn('消息尚未发送',str(caught.exception))
        # A timeout on the message endpoint or a known receipt remains uncertain.
        for envelope in [dict(error,error=dict(error['error'],message='Post https://open.feishu.cn/open-apis/im/v1/messages: dial tcp: timeout')),
                         dict(error,data={'message_id':'om_already_sent'})]:
            with self.assertRaises(SendError) as caught:
                feishu.send_text('fixture','same-key',run=Recorder(envelope,code=1),config=CONFIG)
            self.assertTrue(caught.exception.uncertain)

    def test_missing_message_id_is_uncertain(self):
        run = Recorder({"ok": True, "data": {}})
        with self.assertRaises(SendError) as caught:
            feishu.send_text("x", "k", run=run, config=CONFIG)
        self.assertTrue(caught.exception.uncertain)

    def test_disabled_channel_never_calls_the_cli(self):
        run = Recorder()
        with self.assertRaises(SendError):
            feishu.send_text("x", "k", run=run, config={"enabled": False, "profile": "", "chat_id": ""})
        self.assertIsNone(run.argv)

    def test_unknown_channel_is_rejected(self):
        from core.channels import send
        with self.assertRaises(SendError):
            send("sms", "x")


if __name__ == "__main__":
    unittest.main()
