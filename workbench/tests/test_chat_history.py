"""History adapters must preserve provenance without changing native stores."""
import http.client
import datetime as dt
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from chat_history import HistoryService
from chat_history.sources import Source, discover
from chat_history.parsers import clean, parse_codex
from chat_history.service import project

T = '2026-11-06T10:00:00+08:00'


def codex(session='one', text='请核对面试安排', cwd='/mnt/f/dafeiyu'):
    return [
        {'type':'session_meta','timestamp':T,'payload':{'id':session,'cwd':cwd,'model_provider':'openai','originator':'Codex Desktop'}},
        {'type':'turn_context','timestamp':T,'payload':{'model':'gpt-6.1-sol'}},
        {'type':'response_item','timestamp':T,'payload':{'type':'message','role':'developer','content':[{'type':'text','text':'private host prompt'}]}},
        {'type':'response_item','timestamp':T,'payload':{'type':'message','role':'user','content':[{'type':'input_text','text':text}]}},
        {'type':'response_item','timestamp':T,'payload':{'type':'reasoning','summary':[{'text':'hidden reasoning'}]}},
        {'type':'response_item','timestamp':T,'payload':{'type':'message','role':'assistant','channel':'analysis','content':[{'type':'output_text','text':'hidden analysis'}]}},
        {'type':'response_item','timestamp':T,'payload':{'type':'function_call','name':'read_tasks','call_id':'tool-one','arguments':'{}'}},
        {'type':'response_item','timestamp':T,'payload':{'type':'function_call_output','call_id':'tool-one','output':'已读取任务'}},
        {'type':'response_item','timestamp':T,'payload':{'type':'message','role':'assistant','channel':'final','content':[{'type':'output_text','text':'面试记录已经核对。'}]}},
    ]


def write_log(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows), encoding='utf-8')


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.wsl = self.base / 'linux-home'
        self.windows = self.base / 'windows-home'
        self.codex_root = self.wsl / '.codex/sessions'
        self.claude_root = self.windows / '.claude/projects'
        self.native = self.codex_root / '2026/11/session.jsonl'
        write_log(self.native, codex())
        self.claude = self.claude_root / 'F--dafeiyu/claude-one.jsonl'
        write_log(self.claude, [
            {'type':'user','sessionId':'claude-one','cwd':'F:\\dafeiyu','timestamp':T,'message':{'role':'user','content':'帮我看论文'}},
            {'type':'assistant','sessionId':'claude-one','timestamp':T,'message':{'role':'assistant','model':'cn:deepseek-v4.1-flash','content':[
                {'type':'thinking','thinking':'hidden thinking'}, {'type':'text','text':'这份论文需要补充实验。'},
                {'type':'tool_use','id':'read-one','name':'Read','input':{'path':'paper.md'}}]}},
            {'type':'user','timestamp':T,'message':{'role':'user','content':[{'type':'tool_result','tool_use_id':'read-one','content':'论文内容'}]}},
            {'type':'assistant','isSidechain':True,'timestamp':T,'message':{'role':'assistant','content':'subagent private'}},
        ])
        self.fish = self.base / 'fish/memory.json'
        self.fish.parent.mkdir()
        self.fish.write_text(json.dumps({'main':{'main':{'messages':[
            {'role':'user','content':'西服租好了','ts':1793930400000},
            {'role':'assistant','content':'收到啦。','ts':1793930400000}]}}}), encoding='utf-8')
        self.sources = [Source('codex','codex',self.codex_root,'wsl','Codex'),
                        Source('claude','claude',self.claude_root,'windows','Claude Code'),
                        Source('codex','fish',self.fish,'windows','小鱼历史')]
        self.service = HistoryService(self.base / 'cache',self.sources,clock=lambda:1000)
        self.addCleanup(self.service.close)
        self.service.refresh()

    def test_two_modules_and_project_environment_attribution(self):
        data = self.service.sessions('codex')
        self.assertEqual(len(data['sessions']),2)
        native = next(r for r in data['sessions'] if r['actors'] != ['小鱼'])
        self.assertEqual(native['environments'],['wsl'])
        self.assertEqual(native['project'],'dafeiyu')
        self.assertEqual(native['provider'],'openai')
        self.assertEqual(native['model'],'gpt-6.1-sol')
        claude = self.service.sessions('claude')['sessions'][0]
        self.assertEqual(claude['project'],'dafeiyu')
        self.assertEqual(claude['environments'],['windows'])
        self.assertEqual(self.service.sessions('codex',environment='windows')['sessions'][0]['actors'],['小鱼'])
        self.assertEqual(self.service.sessions('claude',project_filter='unknown')['total'],0)

    def test_text_tools_and_hidden_content_are_separate(self):
        session = self.service.sessions('codex',query='面试')['sessions'][0]
        detail = self.service.detail('codex',session['id'])
        self.assertEqual([r['kind'] for r in detail['messages']],['text','tool_call','tool_result','text'])
        self.assertEqual(detail['messages'][0]['text'],'请核对面试安排')
        for query in ['hidden reasoning','hidden analysis','private host prompt']:
            self.assertEqual(self.service.sessions('codex',query=query)['total'],0)
        claude = self.service.sessions('claude')['sessions'][0]
        rows = self.service.detail('claude',claude['id'])['messages']
        self.assertEqual([r['kind'] for r in rows],['text','text','tool_call','tool_result'])
        self.assertNotIn('hidden',json.dumps(rows))
        self.assertNotIn('subagent private',json.dumps(rows))

    def test_append_partial_line_then_rewrite_and_delete(self):
        before = self.native.read_bytes()
        row = {'type':'response_item','timestamp':'2026-11-06T11:00:00+08:00','payload':{'type':'message','role':'user','content':'新增一条完成反馈'}}
        raw = json.dumps(row,ensure_ascii=False).encode()
        with self.native.open('ab') as stream:stream.write(raw[:30])
        self.service.refresh()
        self.assertEqual(self.service.sessions('codex',query='完成反馈')['total'],0)
        with self.native.open('ab') as stream:stream.write(raw[30:]+b'\n')
        self.service.refresh()
        result = self.service.sessions('codex',query='完成反馈')
        self.assertEqual(result['total'],1)
        self.assertEqual(result['sessions'][0]['message_count'],5)
        self.assertEqual(result['sessions'][0]['preview'],'新增一条完成反馈')
        self.assertTrue(self.native.read_bytes().startswith(before))
        write_log(self.native,codex(text='重写后的内容'))
        self.service.refresh()
        self.assertEqual(self.service.sessions('codex',query='完成反馈')['total'],0)
        self.assertEqual(self.service.sessions('codex',query='重写后')['total'],1)
        self.native.unlink();self.service.refresh()
        self.assertEqual(self.service.sessions('codex')['total'],1)

    def test_copied_native_records_merge_but_keep_both_environments(self):
        other = self.windows / '.codex/sessions'
        write_log(other/'copy.jsonl',codex())
        self.service.sources.append(Source('codex','codex',other,'windows','Windows Codex'))
        self.service.refresh()
        session = self.service.sessions('codex',query='面试')['sessions'][0]
        self.assertEqual(session['environments'],['windows','wsl'])
        self.assertEqual(session['message_count'],4)
        detail = self.service.detail('codex',session['id'])
        self.assertEqual(len(detail['messages']),4)
        self.assertEqual(len(detail['locations']),2)

    def test_missing_source_keeps_cache_and_reports_coverage(self):
        self.native.rename(self.base/'moved.jsonl')
        self.native.parent.rmdir();self.native.parent.parent.rmdir();self.codex_root.rmdir()
        self.service.refresh()
        data = self.service.sessions('codex',query='面试')
        self.assertEqual(data['total'],1)
        self.assertEqual(data['sources'][0]['state'],'missing')

    def test_bridge_metadata_attributes_native_history_without_duplicate_import(self):
        folder = self.wsl / '.cc-connect/sessions';folder.mkdir(parents=True)
        (folder/'codex-deepseek_example.json').write_text(json.dumps({'sessions':{'s':{'agent_session_id':'one','history':[{'content':'duplicate'}]}}}))
        self.service.refresh()
        session = self.service.sessions('codex',query='面试')['sessions'][0]
        self.assertEqual(session['actors'],['白龙'])
        self.assertEqual(session['message_count'],4)

    def test_pagination_is_chronological_and_search_respects_module(self):
        session = self.service.sessions('codex',query='面试')['sessions'][0]
        self.assertEqual(session['preview'],'面试记录已经核对。')
        tail = self.service.detail('codex',session['id'],limit=2)
        self.assertTrue(tail['has_older'])
        self.assertEqual(tail['messages'][-1]['text'],'面试记录已经核对。')
        older = self.service.detail('codex',session['id'],limit=2,offset=tail['older_offset'])
        self.assertFalse(older['has_older'])
        self.assertEqual(older['messages'][0]['text'],'请核对面试安排')
        self.assertEqual(self.service.sessions('claude',query='面试')['total'],0)
        self.assertEqual(self.service.sessions('codex',query='%')['total'],0)
        self.assertTrue(self.service.sessions('codex',limit=1)['has_more'])
        self.assertEqual(len(self.service.sessions('codex',limit=1,offset=1)['sessions']),1)

    def test_no_path_lookup_and_no_native_writes(self):
        originals = {p:p.read_bytes() for p in [self.native,self.claude,self.fish]}
        for invalid in ['../../auth.json','one','0'*63]:
            with self.assertRaises(ValueError):self.service.detail('codex',invalid)
        self.assertIsNone(self.service.detail('claude','0'*64))
        with self.assertRaises(ValueError):self.service.sessions('other')
        with self.assertRaises(ValueError):self.service.sessions('codex',limit=1000)
        for p,content in originals.items():self.assertEqual(p.read_bytes(),content)
        self.assertNotIn('abcdefghijklmnop',clean('Authorization: Bearer abcdefghijklmnop'))

    def test_explicit_source_configuration_replaces_discovery(self):
        config = self.base/'chat-history-sources.json'
        config.write_text(json.dumps([{'module':'codex','kind':'codex','path':str(self.codex_root),'environment':'wsl','label':'测试'}]))
        self.assertEqual(len(discover(self.base)),1)
        self.assertEqual(discover(self.base)[0].path,self.codex_root)

    def test_titles_and_removed_source_configuration_refresh_without_native_changes(self):
        index = self.codex_root.parent/'session_index.jsonl'
        index.write_text(json.dumps({'id':'one','thread_name':'面试安排复盘'})+'\n')
        self.service.refresh()
        result = self.service.sessions('codex',query='复盘')
        self.assertEqual(result['sessions'][0]['title'],'面试安排复盘')
        self.service.sources = [s for s in self.sources if s.kind != 'codex']
        self.service.refresh()
        self.assertEqual(self.service.sessions('codex')['total'],1)
        self.assertEqual(project('F:\\dafeiyu\\.claude\\worktrees\\test-branch'),'dafeiyu')
        self.assertEqual(project('/mnt/f/dafeiyu/.claude/worktrees/test-branch'),'dafeiyu')

    def test_complete_last_line_and_interrupted_index_are_resumable(self):
        rows = codex(text='不用换行也能读到')
        self.native.write_text('\n'.join(json.dumps(r,ensure_ascii=False) for r in rows),encoding='utf-8')
        self.service.refresh()
        self.assertEqual(self.service.sessions('codex',query='不用换行')['total'],1)
        write_log(self.native,codex(text='索引中断后的恢复'))
        def interrupted(row, meta):
            result = parse_codex(row,meta)
            if any(m['role']=='user' for m in result):self.service.stop.set()
            return result
        with patch('chat_history.service.parse_codex',side_effect=interrupted):
            self.service.refresh()
        self.service.stop.clear();self.service.refresh()
        result = self.service.sessions('codex',query='索引中断后的恢复')['sessions'][0]
        self.assertEqual(result['message_count'],4)

    def test_recent_uses_message_time_and_all_sources_without_keyword_filter(self):
        extra = self.windows/'.codex-free/sessions'
        write_log(extra/'copy.jsonl',codex())
        linux_claude = self.wsl/'.claude/projects'
        write_log(linux_claude/'new.jsonl',[{'type':'user','sessionId':'linux-claude','timestamp':T,
            'message':{'role':'user','content':'交了'}}])
        self.service.sources += [Source('codex','codex',extra,'windows','另一个 Codex'),
                                 Source('claude','claude',linux_claude,'wsl','WSL Claude')]
        rows = codex()
        for stamp,text in [('2026-11-03T10:00:00+08:00','窗口以外的旧话'),
                           ('2026-11-08T10:00:00+08:00','未来记录'),
                           ('2026-11-06T10:01:00+08:00','弄好了')]:
            rows.append({'type':'response_item','timestamp':stamp,'payload':{'type':'message','role':'user','content':text}})
        write_log(self.native,rows)
        self.service.refresh()
        until=dt.datetime.fromisoformat('2026-11-06T11:00:00+08:00').timestamp()
        data=self.service.recent('codex',until=until)
        self.assertIn('弄好了',data['text'])
        self.assertNotIn('窗口以外的旧话',data['text']);self.assertNotIn('未来记录',data['text'])
        self.assertNotIn('hidden analysis',data['text']);self.assertNotIn('已读取任务',data['text'])
        # A copied native transcript contributes one message, with both locations.
        original=[r for r in data['messages'] if r['text']=='请核对面试安排']
        self.assertEqual(len(original),1)
        locations=data['conversations'][original[0]['session_id']]['locations']
        self.assertEqual({r['environment'] for r in locations},{'windows','wsl'})
        self.assertTrue(any(r['text']=='西服租好了' for r in data['messages']))
        self.assertIn('交了',self.service.recent('claude',until=until)['text'])

    def test_recent_reports_budget_and_prioritizes_user_feedback(self):
        rows=codex()
        for i in range(50):
            rows.append({'type':'response_item','timestamp':T,'payload':{'type':'message','role':'assistant','content':str(i)+'建议'*1500}})
        rows.append({'type':'response_item','timestamp':'2026-11-06T11:00:00+08:00','payload':{'type':'message','role':'user','content':'已经办好'+('细节'*1500)}})
        rows.append({'type':'response_item','timestamp':'2026-11-06T11:30:00+08:00','payload':{'type':'message','role':'user','content':'8765 的架构已经完善'+('技术讨论'*1000)}})
        write_log(self.native,rows);self.service.refresh()
        until=dt.datetime.fromisoformat('2026-11-06T12:00:00+08:00').timestamp()
        data=self.service.recent('codex',max_chars=6000,until=until)
        self.assertLessEqual(len(data['text']),6000)
        self.assertGreater(data['omitted_messages'],0);self.assertGreater(data['truncated_messages'],0)
        self.assertEqual(data['matched_messages'],data['included_messages']+data['omitted_messages'])
        self.assertTrue(any(r['text'].startswith('已经办好') for r in data['messages']))
        self.assertEqual(json.loads(data['text'])['messages'],data['messages'])

    def test_recent_explicitly_marks_unavailable_sources_even_with_cached_messages(self):
        self.native.rename(self.base/'moved.jsonl')
        self.native.parent.rmdir();self.native.parent.parent.rmdir();self.codex_root.rmdir()
        self.service.refresh()
        data=self.service.recent('codex',until=dt.datetime.fromisoformat(T).timestamp())
        self.assertFalse(data['coverage_complete'])
        self.assertTrue(any(s['state']=='missing' for s in data['sources']))
        self.assertTrue(any(r['text']=='请核对面试安排' for r in data['messages']))

    def test_recent_excludes_machine_approval_transcripts_from_user_feedback(self):
        write_log(self.codex_root/'review.jsonl',codex(session='review',text='The following is the Codex agent history whose request action you are assessing. 已经完成面试'))
        (self.codex_root.parent/'session_index.jsonl').write_text(json.dumps({'id':'review','thread_name':'Guardian review'})+'\n')
        self.service.refresh()
        data=self.service.recent('codex',until=dt.datetime.fromisoformat(T).timestamp())
        self.assertGreater(data['excluded_internal_messages'],0)
        self.assertNotIn('request action you are assessing',data['text'])
        self.assertTrue(any(r['text']=='请核对面试安排' for r in data['messages']))

    def test_scheduled_collection_refreshes_and_reuses_shared_modules(self):
        from store import Store
        from reminder_core.inputs.service import InputService
        rows=codex(text='刚刚弄好了，别再安排')
        write_log(self.native,rows)
        originals={p:p.read_bytes() for p in [self.native,self.claude,self.fish]}
        inputs=InputService(Store(self.base/'inputs.sqlite3'))
        for parser,path in [('codex',self.codex_root),('claude',self.claude_root)]:
            source=inputs.save_source({'spec':{'name':parser,'connector':'local.files','parser':parser,
                'selection':{'mode':'window','lookback_hours':48},'purpose':'evidence'},'binding':{'path':str(path)}})
            records,receipt=inputs.coordinator.read(source,cutoff=dt.datetime.fromisoformat(T))
            self.assertTrue(receipt['ok'],receipt)
            self.assertEqual(receipt['cache'],'message-index')
            self.assertTrue(records)
            if parser=='codex': self.assertTrue(any('刚刚弄好了' in r['text'] for r in records))
        for path,content in originals.items():self.assertEqual(path.read_bytes(),content)

    def test_scheduled_history_failure_is_not_reported_as_empty(self):
        from store import Store
        from reminder_core.inputs.service import InputService
        inputs=InputService(Store(self.base/'inputs.sqlite3'))
        source=inputs.save_source({'spec':{'name':'missing','connector':'local.files','parser':'codex',
            'selection':{'mode':'window','lookback_hours':48}},'binding':{'path':str(self.base/'missing')}})
        records,receipt=inputs.coordinator.read(source)
        self.assertFalse(receipt['ok'])
        self.assertEqual(records,[])
        self.assertEqual(receipt['error_code'],'SOURCE_UNAVAILABLE')


class HistoryHTTPTests(unittest.TestCase):
    setUp = HistoryTests.setUp

    def test_history_reads_are_not_reported_as_saved_actions(self):
        from runtime import application_components
        app=application_components(self.base/'chat.sqlite3',launch_ready=False)
        app._history=self.service
        self.addCleanup(app.close)
        sid=self.service.sessions('codex',query='面试')['sessions'][0]['id']
        responses=iter([{'content':[{'type':'tool_use','id':'read','name':'read_conversation','input':{'module':'codex','id':sid}}]},
                        {'content':[{'type':'text','text':'我查到之前核对过面试安排。'}]}])
        result=app.chat({'messages':[{'role':'user','content':'之前聊过面试吗'}]},lambda body,tools:next(responses))
        self.assertEqual(result['content'],[{'type':'text','text':'我查到之前核对过面试安排。'}])

    def test_fish_can_find_completed_items_omitted_from_open_snapshot(self):
        from runtime import application_components
        app=application_components(self.base/'items.sqlite3',launch_ready=False)
        self.addCleanup(app.close)
        app.store.upsert_item({'item_id':'research:ppt','title':'科研汇报 PPT','deadline':None,'notify_at':None},None)
        with app.store.connect() as db:
            db.execute("UPDATE items SET status='completed' WHERE item_id='research:ppt'")
        _,handlers=app.chat_tools()
        result=handlers['read_tasks']({},None,'test')
        self.assertTrue(any(r['item_id']=='research:ppt' and r['status']=='completed' for r in result['items']))

    def test_fish_uses_the_same_search_and_bounded_read_interface(self):
        from runtime import application_components
        app = application_components(self.base/'tools.sqlite3',launch_ready=False)
        app._history = self.service
        self.addCleanup(app.close)
        schemas, handlers = app.chat_tools()
        self.assertTrue({'search_conversations','read_conversation'} <= {s['name'] for s in schemas})
        result = handlers['search_conversations']({'module':'codex','query':'面试'},None,'test')
        self.assertEqual(result['total'],1)
        sid = result['sessions'][0]['id']
        detail = handlers['read_conversation']({'module':'codex','id':sid},None,'test')
        self.assertTrue(any(m['text']=='请核对面试安排' for m in detail['messages']))
        write_log(self.native,codex(text='完整正文'*2000));self.service.refresh()
        detail = app.read_history('codex',sid)
        user = next(m for m in detail['messages'] if m['role']=='user')
        self.assertLess(len(user['text']),3100)
        self.assertIn('截短',user['text'])

    def test_http_pages_filters_detail_and_auth(self):
        from serve import Console
        server = Console(('127.0.0.1',0),self.base/'app.sqlite3',remote_password='test-password',allow_local=True)
        server.application._history = self.service
        thread = threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
        def request(path):
            connection = http.client.HTTPConnection('127.0.0.1',server.server_port)
            connection.request('GET',path);response = connection.getresponse()
            status,body = response.status,response.read();connection.close();return status,body
        code,body = request('/?view=codex')
        self.assertEqual(code,200);self.assertIn(b'data-history-module="codex"',body)
        self.assertEqual(request('/chat-history.js')[0],200)
        code,body = request('/api/history/codex/sessions?environment=wsl')
        self.assertEqual(code,200);data=json.loads(body);self.assertEqual(data['total'],1)
        sid=data['sessions'][0]['id']
        self.assertEqual(request('/api/history/codex/sessions/'+sid)[0],200)
        self.assertEqual(request('/api/history/claude/sessions/'+sid)[0],404)
        self.assertEqual(request('/api/history/other/sessions')[0],404)
        self.assertEqual(request('/api/history/codex/sessions?limit=bad')[0],400)
        server.allow_local=False
        self.assertEqual(request('/api/history/codex/sessions')[0],401)


if __name__ == '__main__':
    unittest.main()
