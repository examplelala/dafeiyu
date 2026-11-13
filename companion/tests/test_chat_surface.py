"""A hidden desktop avatar must not reject an explicit web chat."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from common import PetClient

class ChatSurfaceTests(unittest.TestCase):
    def test_chat_recovers_none_as_web_without_showing_desktop_or_resending(self):
        client=PetClient()
        def call(path,body=None,**kwargs):
            if path.endswith('/config'):return {'main':{'pets':[{'id':'main','display':'none'}]}}
            return {'ok':True}
        with patch.object(client,'call',side_effect=call) as request:
            client.chat('铁塔AI面试我面完了')
        self.assertEqual(request.call_args_list[1].args[1],{'id':'main','display':'web'})
        self.assertEqual(sum('/chat?' in c.args[0] for c in request.call_args_list),1)

    def test_existing_surface_stays_and_uncertain_chat_is_never_retried(self):
        client=PetClient()
        def call(path,body=None,**kwargs):
            if path.endswith('/config'):return {'main':{'pets':[{'id':'main','display':'desktop'}]}}
            raise RuntimeError('timeout')
        with patch.object(client,'call',side_effect=call) as request:
            with self.assertRaises(RuntimeError):client.chat('hello')
        self.assertEqual(request.call_count,2)
