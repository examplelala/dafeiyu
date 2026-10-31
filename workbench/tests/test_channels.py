"""The shared channel is the only egress; these tests guard its contract."""
import json
import subprocess
import sys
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

    def __call__(self, argv, **kwargs):
        self.argv = argv
        return completed(self.payload, self.code)


class FeishuChannelTests(unittest.TestCase):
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
