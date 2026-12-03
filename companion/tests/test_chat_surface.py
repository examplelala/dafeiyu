"""Retired native chat must not generate or send anything."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from common import PetClient

class ChatSurfaceTests(unittest.TestCase):
    def test_retired_chat_never_calls_the_native_model(self):
        client=PetClient()
        with patch.object(client,'call') as call:
            with self.assertRaisesRegex(RuntimeError,'对话已关闭'):
                client.chat('你好')
        call.assert_not_called()
