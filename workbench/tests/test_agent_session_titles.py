"""Session labels follow native titles instead of cc-connect's internal IDs."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app import agent_chat
from chat_history import HistoryService
from chat_history.sources import Source


class AgentSessionTitleTests(unittest.TestCase):
    def rows(self, records, names=None, custom=None):
        key='feishu:'+agent_chat.AGENTS['daxiaojie']['chat_id']+':user'
        data={'sessions':records,'user_sessions':{key:list(records)},'active_session':{key:list(records)[-1]},'session_names':custom or {}}
        lookup=Mock(return_value=names or {})
        with patch.object(agent_chat,'_read_store',return_value=data):
            result=agent_chat.sessions('daxiaojie',title_lookup=lookup)
        return {row['id']:row for row in result['sessions']},lookup

    def test_native_title_replaces_id_and_stale_prompt_custom_rename_wins(self):
        records={'s18':{'name':'s18','agent_session_id':'a'},'s19':{'name':'旧的第一句话','agent_session_id':'b'}}
        names={'a':{'name':'工作台登录状态修复','source':'title'},'b':{'name':'投递进展整理','source':'title'}}
        rows,lookup=self.rows(records,names)
        self.assertEqual(rows['s18']['name'],'工作台登录状态修复')
        self.assertEqual(rows['s19']['name'],'投递进展整理')
        lookup.assert_called_once_with('claude',['a','b'])
        rows,_=self.rows(records,names,{'b':'我手动命名的会话'})
        self.assertEqual(rows['s19']['name'],'我手动命名的会话')

    def test_past_native_title_survives_cleared_mirror_history(self):
        rows,_=self.rows({'s17':{'name':'','history':[],'agent_session_id':'','past_agent_session_ids':['native-old']}},
                         {'native-old':{'name':'修复大肥鱼登录问题','source':'title'}})
        self.assertEqual(rows['s17']['name'],'修复大肥鱼登录问题')
        self.assertEqual(rows['s17']['agent_session_id'],'native-old')

    def test_first_user_message_and_empty_session_labels_are_honest(self):
        rows,_=self.rows({'s1':{'name':'','agent_session_id':'native','history':[]},
                         's2':{'name':'会话 s2','history':[{'role':'assistant','content':'hello'},{'role':'user','content':'  帮我核对\n面试安排  '}]},
                         's18':{'name':'','history':[]}},
                         {'native':{'name':'整理求职进展','source':'first_message'}})
        self.assertEqual(rows['s1']['name'],'整理求职进展')
        self.assertEqual(rows['s2']['name'],'帮我核对 面试安排')
        self.assertEqual(rows['s18']['name'],'新会话')
        self.assertEqual(rows['s18']['name_source'],'empty')


class NativeTitleIndexTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.native=self.root/'claude'/'one.jsonl';self.native.parent.mkdir()
        self.events=[{'type':'user','sessionId':'one','message':{'role':'user','content':'第一条用户提问'}},
                     {'type':'ai-title','aiTitle':'AI生成的实际标题'}]
        self.write()
        self.service=HistoryService(self.root/'index',[Source('claude','claude',self.native.parent,'wsl','Claude')],clock=lambda:1000)
        self.addCleanup(self.service.close);self.service.refresh()
    def write(self):self.native.write_text(''.join(json.dumps(row,ensure_ascii=False)+'\n' for row in self.events))
    def test_ai_title_is_used_and_custom_title_is_not_overwritten_by_later_summary(self):
        self.assertEqual(self.service.native_names('claude',['one'])['one'],{'name':'AI生成的实际标题','source':'title'})
        self.events += [{'type':'custom-title','customTitle':'手动设置的新标题'},
                        {'type':'ai-title','aiTitle':'之后生成的标题'},
                        {'type':'summary','summary':'历史摘要'}]
        self.write();self.service.refresh()
        self.assertEqual(self.service.native_names('claude',['one'])['one']['name'],'手动设置的新标题')
        self.assertEqual(self.service.native_names('codex',['one']),{})
    def test_old_cached_metadata_recovers_ai_title_without_transcript_changes(self):
        original=self.native.read_bytes()
        with self.service.connect() as db,db:
            row=db.execute('SELECT id,metadata FROM history_files').fetchone();meta=json.loads(row['metadata'])
            for key in ('claude_title_schema','title','title_priority'):meta.pop(key,None)
            db.execute('UPDATE history_files SET metadata=? WHERE id=?',(json.dumps(meta),row['id']))
        self.service.refresh()
        self.assertEqual(self.service.native_names('claude',['one'])['one']['name'],'AI生成的实际标题')
        self.assertEqual(self.native.read_bytes(),original)
