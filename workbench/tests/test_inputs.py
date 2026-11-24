"""Inspection inputs: real file/SQLite boundaries, fake remote providers."""
import copy
import datetime as dt
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
import sys

sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parents[2])]
from store import Store, TZ
from reminder_core.repository import TaskRepository
from reminder_core.inputs.service import InputService
from reminder_core.inputs.contracts import InputError
from reminder_core.inputs.credentials import SecretStore
from reminder_core.executors import ScanExecutor
from chat_history import HistoryService
from chat_history.sources import Source


class InputTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.store=Store(self.root/'a'/'test.sqlite3');TaskRepository(self.store)
        self.service=InputService(self.store)

    def source(self,path,**overrides):
        spec=dict(name='笔记',connector='local.files',parser='text',resource={},purpose='reference',selection={'mode':'current'})
        spec.update(overrides)
        return self.service.save_source({'spec':spec,'binding':{'path':str(path)}})

    def test_local_preview_and_persisted_evidence_are_independent_of_file_changes(self):
        path=self.root/'note.md';path.write_text('下周提交材料',encoding='utf-8')
        source=self.source(path)
        rows,receipt=self.service.coordinator.read(source,preview=True)
        self.assertTrue(receipt['ok']);self.assertEqual(rows[0]['text'],'下周提交材料')
        bundle=self.service.coordinator.collect('example-run')
        path.write_text('材料已经变了',encoding='utf-8')
        saved=self.service.repo.bundle('example-run')
        self.assertEqual(saved,bundle)
        self.assertTrue(any(r['text']=='下周提交材料' for r in saved['reference']))
        rows,_=self.service.coordinator.read(source,preview=True)
        self.assertEqual(rows[0]['text'],'材料已经变了')

    def test_preview_does_not_write_text_cache_or_create_long_term_source(self):
        path=self.root/'temporary.txt';path.write_text('仅本次',encoding='utf-8')
        before=len(self.service.repo.list())
        accepted=self.service.start_operation('preview',{'request_key':'preview-once','draft':dict(name='临时材料',connector='local.files',parser='text',resource={},selection={'mode':'current'},purpose='reference'),'binding':{'path':str(path)}})
        for _ in range(100):
            result=self.service.repo.operation(accepted['operation_id'])
            if result['status'] not in ('pending','running'): break
            time.sleep(.02)
        self.assertEqual(result['status'],'succeeded',result)
        self.assertEqual(len(self.service.repo.list()),before)
        import sqlite3
        with sqlite3.connect(self.store.path.parent/'input-cache/files.sqlite3') as db:
            self.assertEqual(db.execute('SELECT count(*) FROM texts').fetchone()[0],0)

    def test_profiles_rebind_after_move_without_exporting_paths_or_credentials(self):
        path=self.root/'old-location.md';path.write_text('资料',encoding='utf-8')
        source=self.source(path)
        profile=self.service.export()
        self.assertNotIn(str(path),json.dumps(profile))
        other=InputService(Store(self.root/'b'/'new.sqlite3'))
        other.import_profile({'profile':profile})
        moved=other.repo.get(source['id'])
        self.assertIsNone(moved['binding']);self.assertEqual(moved['state'],'unbound')
        rows,receipt=other.coordinator.read(moved,preview=True)
        self.assertFalse(receipt['ok']);self.assertEqual(rows,[])
        new_path=self.root/'new-location.md';new_path.write_text('新电脑',encoding='utf-8')
        moved=other.save_source({'spec':moved['spec'],'binding':{'path':str(new_path)},'expected_revision':moved['revision']},moved['id'])
        rows,receipt=other.coordinator.read(moved,preview=True)
        self.assertEqual(rows[0]['text'],'新电脑');self.assertTrue(receipt['ok'])

    def test_optional_internal_rules_survive_import_over_default_templates(self):
        source=self.service.repo.get('internal-conversations')
        spec=dict(source['spec'],enabled=True)
        self.service.save_source({'spec':spec,'expected_revision':source['revision']},source['id'])
        other=InputService(Store(self.root/'other.sqlite3'))
        other.import_profile({'profile':self.service.export()})
        self.assertTrue(other.repo.get('internal-conversations')['spec']['enabled'])

    def test_expired_disabled_missing_and_mandatory_sources(self):
        path=self.root/'expired.md';path.write_text('旧材料')
        source=self.source(path,lifecycle={'mode':'until','until':(dt.datetime.now(TZ)-dt.timedelta(days=1)).isoformat()})
        self.assertEqual(source['state'],'expired')
        bundle=self.service.coordinator.collect()
        self.assertNotIn(source['id'],[r['source_id'] for r in bundle['receipts']])
        with self.assertRaises(InputError): self.service.repo.archive('internal-items',1)
        with self.assertRaises(InputError):
            mandatory=self.service.repo.get('internal-items')
            self.service.save_source({'spec':dict(mandatory['spec'],enabled=False),'expected_revision':1},mandatory['id'])
        fresh=self.source(path,lifecycle={'mode':'persistent'});path.unlink()
        _,receipt=self.service.coordinator.read(fresh,preview=True)
        self.assertFalse(receipt['ok']);self.assertIn('不可访问',receipt['error'])

    def test_include_exclude_and_modification_window(self):
        folder=self.root/'notes';folder.mkdir()
        (folder/'yes.md').write_text('纳入')
        (folder/'skip.md').write_text('排除')
        (folder/'other.txt').write_text('其他')
        source=self.source(folder,selection={'mode':'window','lookback_hours':1,'include':['**/*.md'],'exclude':['skip.md']})
        rows,_=self.service.coordinator.read(source,preview=True)
        self.assertEqual([r['text'] for r in rows],['纳入'])
        self.assertIsNone(rows[0]['event_at'])
        old=time.time()-7200;os.utime(folder/'yes.md',(old,old))
        rows,_=self.service.coordinator.read(source,preview=True);self.assertEqual(rows,[])

    def test_generic_documents_and_invalid_formats(self):
        for suffix,parser,text,expected in [('.json','json','{"事项":"提交"}','提交'),('.csv','csv','事项,状态\n提交,未完成','未完成'),('.md','memory','# 记忆\n偏好简短回答','偏好')]:
            path=self.root/('data'+suffix);path.write_text(text,encoding='utf-8')
            rows,receipt=self.service.coordinator.read(self.source(path,parser=parser),preview=True)
            self.assertTrue(receipt['ok']);self.assertIn(expected,rows[0]['text'])
        path=self.root/'bad.json';path.write_text('not json')
        _,receipt=self.service.coordinator.read(self.source(path,parser='json'),preview=True)
        self.assertFalse(receipt['ok'])

    def test_validation_and_optimistic_version_and_idempotence(self):
        path=self.root/'file.txt';path.write_text('正文')
        body={'request_key':'save-once','spec':{'name':'来源','connector':'local.files','parser':'text','resource':{},'selection':{'mode':'current'}},'binding':{'path':str(path)}}
        one=self.service.save_source(body);two=self.service.save_source(body)
        self.assertEqual(one['id'],two['id'])
        bad=copy.deepcopy(body);bad['spec']['name']='别的'
        with self.assertRaises(InputError): self.service.save_source(bad)
        with self.assertRaises(InputError): self.service.save_source({'spec':one['spec'],'expected_revision':99},one['id'])
        with self.assertRaises(InputError): self.source(path,resource={'shell':'anything'})
        with self.assertRaises(InputError): self.source(path,parser='codex')
        before=len(self.service.repo.list())
        profile=self.service.export();profile['sources'].append({'id':'bad','spec':{'name':'bad','connector':'unknown'}})
        with self.assertRaises(InputError): self.service.import_profile({'profile':profile})
        self.assertEqual(len(self.service.repo.list()),before)

    def test_imap_connections_are_generic_and_secrets_never_enter_profile_or_state(self):
        connection=self.service.connection({'kind':'imap','name':'QQ 示例','config':{'host':'imap.qq.com','username':'example@qq.com','port':993},'password':'unit-secret-only'})
        source=self.service.save_source({'spec':{'name':'通知','connector':'mail.imap','resource':{'mailbox':'INBOX'},'selection':{'mode':'window','lookback_hours':48}},'binding':{'connection_id':connection['id']}})
        self.assertEqual(source['state'],'ready')
        self.assertNotIn('unit-secret-only',json.dumps(self.service.state()))
        self.assertNotIn('example@qq.com',json.dumps(self.service.export()))
        self.assertEqual(SecretStore(self.store.path.parent).read(connection['id'])['password'],'unit-secret-only')
        if os.name!='nt': self.assertEqual((self.store.path.parent/'input-secrets'/f"{connection['id']}.json").stat().st_mode&0o777,0o600)

    def test_chat_auto_detection_nested_directory_message_times_and_no_cross_source_prune(self):
        root=self.root/'sessions';folder=root/'2026'/'11';folder.mkdir(parents=True)
        stamp=dt.datetime.now(TZ).isoformat()
        def write(path,identity,text):
            rows=[{'type':'session_meta','payload':{'id':identity}}, {'type':'response_item','timestamp':stamp,'payload':{'type':'message','role':'user','content':[{'type':'input_text','text':text}]}}]
            path.write_text(''.join(json.dumps(r)+'\n' for r in rows),encoding='utf-8')
        write(folder/'one.jsonl','one','我已经提交了')
        source=self.source(root,parser='auto',purpose='evidence',selection={'mode':'window','lookback_hours':48})
        rows,receipt=self.service.coordinator.read(source,preview=False)
        self.assertTrue(receipt['ok'],receipt);self.assertEqual(rows[0]['actor'],'user');self.assertEqual(rows[0]['event_at'],stamp[:19]+stamp[-6:])
        other=self.root/'other.jsonl';write(other,'other','另一份记录')
        native=Source('codex','codex',other,'local','other')
        history=HistoryService(self.store.path.parent,sources=[native]);history.refresh(sources=[native],prune=False)
        self.service.coordinator.read(source,preview=False)
        with history.connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM history_files WHERE source_id=?',(native.id,)).fetchone()[0],1)
        write(folder/'excluded.jsonl','excluded','这条应被排除')
        self.service.coordinator.read(source,preview=False)
        spec=copy.deepcopy(source['spec']);spec['selection']['exclude']=['**/excluded.jsonl']
        source=self.service.save_source({'spec':spec,'expected_revision':source['revision']},source['id'])
        records,receipt=self.service.coordinator.read(source,preview=False)
        self.assertTrue(receipt['ok']);self.assertFalse(any('这条应被排除' in r['text'] for r in records))
        history.close()

    def test_budget_and_failure_receipts_are_saved(self):
        path=self.root/'long.txt';path.write_text('材料'*20000,encoding='utf-8')
        source=self.source(path)
        rows,receipt=self.service.coordinator.read(source,preview=True,max_chars=3000)
        self.assertTrue(receipt['ok']);self.assertTrue(rows[0]['truncated']);self.assertFalse(receipt['coverage_complete'])
        path.unlink();bundle=self.service.coordinator.collect('failed-source')
        saved=next(r for r in bundle['receipts'] if r['source_id']==source['id'])
        self.assertFalse(saved['ok']);self.assertTrue(any(r['ok'] for r in bundle['receipts']))

    def test_only_actual_user_feedback_can_change_state(self):
        at=dt.datetime.now(TZ).isoformat()
        record={'evidence_id':'ev','purpose':'evidence','actor':'assistant','kind':'message','event_at':at,'text':'已经完成'}
        plan={'candidates':[],'state_updates':[{'item_id':'a','status':'completed','evidence':'已经完成','observed_at':at,'evidence_ids':['ev']}]}
        with self.assertRaises(ValueError): ScanExecutor.validate_evidence(plan,{'evidence':[record],'reference':[]})

        record['actor']='user';ScanExecutor.validate_evidence(plan,{'evidence':[record],'reference':[]})
        record['kind']='document'
        with self.assertRaises(ValueError): ScanExecutor.validate_evidence(plan,{'evidence':[record],'reference':[]})

    def test_claude_compaction_is_kept_as_reference_not_original_user_evidence(self):
        path = self.root / 'claude-summary.jsonl'
        at = dt.datetime.now(TZ).isoformat()
        summary = 'This session is being continued from a previous conversation that ran out of context.\nSummary: 之前提交了材料'
        path.write_text(''.join(json.dumps({'type': 'user', 'sessionId': 'summary-test',
            'uuid': str(index), 'timestamp': at, 'message': {'role': 'user', 'content': text}}) + '\n'
            for index, text in enumerate(['原始用户消息', summary])), encoding='utf-8')
        source = self.source(path, parser='claude', purpose='evidence',
            selection={'mode': 'window', 'lookback_hours': 48})
        bundle = self.service.coordinator.collect('summary-test')
        messages = [r for r in bundle['evidence'] if r['source_id'] == source['id']]
        references = [r for r in bundle['reference'] if r['source_id'] == source['id']]
        self.assertEqual([r['text'] for r in messages], ['原始用户消息'])
        self.assertEqual([r['text'] for r in references], [summary])
        self.assertEqual((references[0]['actor'], references[0]['kind']), ('system', 'summary'))

    def test_imap_worker_uses_received_time_and_never_marks_read(self):
        from reminder_core.inputs.imap_worker import read_mail
        from unittest.mock import Mock
        client=Mock();client.select.return_value=('OK',[]);client.response.return_value=('UIDVALIDITY',[b'42'])
        def uid(command,*args):
            if command=='search':return 'OK',[b'7']
            return 'OK',[(b'7 (INTERNALDATE "21-Nov-2026 10:00:00 +0800" RFC822.SIZE 100)',
                b'Date: Wed, 01 Jan 2020 00:00:00 +0000\r\nSubject: Interview\r\nFrom: example@test.invalid\r\nContent-Type: text/plain; charset=utf-8\r\n\r\nPlease confirm')]
        client.uid.side_effect=uid
        with patch('reminder_core.inputs.imap_worker.imaplib.IMAP4_SSL',return_value=client) as factory:
            result=read_mail(dict(host='imap.qq.com',username='test@qq.com',password='unit-only',since='2026-11-20T00:00:00+08:00',until='2026-11-22T00:00:00+08:00'))
        self.assertEqual(factory.call_args.args[0],'imap.qq.com')
        self.assertTrue(client.select.call_args.kwargs['readonly'])
        self.assertIn('BODY.PEEK',client.uid.call_args_list[-1].args[-1])
        self.assertEqual(result['emails'][0]['at'],'2026-11-21T10:00:00+08:00')
        self.assertIn('42:7',result['emails'][0]['id'])

    def test_feishu_bitable_pagination_and_failure_are_explicit(self):
        connection=self.service.connection({'kind':'feishu','name':'测试飞书','config':{}})
        source=self.service.save_source({'spec':{'name':'表格','connector':'feishu.bitable','resource':{'app_token':'app','table_id':'table'},'selection':{'mode':'current'}},'binding':{'connection_id':connection['id']}})
        responses=[{'ok':True,'data':{'items':[{'record_id':'a','fields':{'状态':'待确认'}}],'has_more':True,'page_token':'next'}},
                   {'ok':True,'data':{'items':[{'record_id':'b','fields':{'状态':'已确认'}}],'has_more':False}}]
        with patch('reminder_core.mcp_client.call_tool',side_effect=responses) as call:
            records,receipt=self.service.coordinator.read(source,preview=True)
        self.assertTrue(receipt['ok']);self.assertEqual(len(records),2)
        self.assertEqual(call.call_args_list[1].args[2]['params']['page_token'],'next')
        self.assertTrue(call.call_args.kwargs['raw'])
        with patch('reminder_core.mcp_client.call_tool',side_effect=[responses[0],{'error':'unavailable'}]):
            records,receipt=self.service.coordinator.read(source,preview=True)
        self.assertFalse(receipt['ok']);self.assertEqual(records,[])

    def test_generic_sheet_fields_and_web_content(self):
        import subprocess
        connection=self.service.connection({'kind':'feishu','name':'飞书','config':{}})
        source=self.service.save_source({'spec':{'name':'任意表格','connector':'feishu.sheets','resource':{'spreadsheet_token':'example','sheet_id':'sheet','key_columns':'编号'},'selection':{'mode':'current'}},'binding':{'connection_id':connection['id']}})
        with patch('feishu.run_json',return_value=({'ok':True,'data':{'annotated_csv':'[row=1] 编号,事情,状态\n[row=2] one,借书,未完成\n'}},subprocess.CompletedProcess([],0))):
            records,receipt=self.service.coordinator.read(source,preview=True)
        self.assertTrue(receipt['ok']);self.assertEqual(records[0]['fields']['事情'],'借书')
        self.assertEqual(records[0]['identity_quality'],'strong')
        source=self.service.save_source({'spec':{'name':'网页','connector':'web.page','resource':{'url':'https://example.com/notices'},'selection':{'mode':'current'}},'binding':{}})
        with patch('reminder_core.web_fetcher.PublicWebFetcher.fetch',return_value={'text':'公告内容','final_url':'https://example.com/notices'}):
            records,receipt=self.service.coordinator.read(source,preview=True)
        self.assertTrue(receipt['ok']);self.assertEqual(records[0]['text'],'公告内容')

    def test_scan_uses_bundle_and_reference_failure_prevents_application(self):
        from reminder_core.settings import DEFAULTS
        planner=lambda *args:({'candidates':[],'state_updates':[]},0,'{}')
        executor=ScanExecutor(planner=planner,store=self.store)
        executor.inputs=self.service
        reader=self.service.coordinator.readers['dafeiyu.records'];original=reader.read
        def read(source,ctx):
            if source['spec']['resource']['collection']=='items':raise OSError('unavailable')
            return original(source,ctx)
        with patch.object(reader,'read',side_effect=read),patch.object(self.service,'delivery_checks',return_value={'ok':True}):
            result=executor.execute({'config':DEFAULTS,'apply':True})
        self.assertTrue(result.ok,result.error)
        self.assertFalse(result.payload['delivery_checks']['ok'])
        self.assertTrue(any(not r['ok'] and r['mandatory'] for r in result.sources.values()))


    def test_chat_preview_reuses_cache_without_advancing_official_offset(self):
        import sqlite3
        path=self.root/'chat.jsonl';stamp=dt.datetime.now(TZ).isoformat()
        rows=[{'type':'session_meta','payload':{'id':'preview-thread'}},
              {'type':'response_item','timestamp':stamp,'payload':{'type':'message','role':'user','content':'原始消息'}}]
        path.write_text(''.join(json.dumps(r)+'\n' for r in rows),encoding='utf-8')
        source=self.source(path,parser='codex',purpose='evidence',selection={'mode':'window','lookback_hours':48})
        _,receipt=self.service.coordinator.read(source,preview=False);self.assertTrue(receipt['ok'],receipt)
        cache=self.store.path.parent/'chat-history.sqlite3'
        from contextlib import closing
        with closing(sqlite3.connect(cache)) as db:old=db.execute('SELECT offset FROM history_files WHERE path=?',(str(path),)).fetchone()[0]
        with path.open('a',encoding='utf-8') as stream:
            stream.write(json.dumps({'type':'response_item','timestamp':stamp,'payload':{'type':'message','role':'user','content':'新增反馈'}})+'\n')
        records,receipt=self.service.coordinator.read(source,preview=True)
        self.assertTrue(receipt['ok'],receipt);self.assertTrue(any(r['text']=='新增反馈' for r in records))
        with closing(sqlite3.connect(cache)) as db:
            self.assertEqual(db.execute('SELECT offset FROM history_files WHERE path=?',(str(path),)).fetchone()[0],old)
            self.assertEqual(db.execute('SELECT count(*) FROM history_messages').fetchone()[0],1)

    def test_structured_filters_run_before_preview_limit(self):
        import subprocess
        connection=self.service.connection({'kind':'feishu','name':'筛选测试','config':{}})
        source=self.service.save_source({'spec':{'name':'活跃记录','connector':'feishu.sheets','resource':{'spreadsheet_token':'example','sheet_id':'sheet'},
            'selection':{'mode':'current','filters':[{'field':'状态','op':'in','value':['待确认','进行中']}]}},'binding':{'connection_id':connection['id']}})
        csv='[row=1] 编号,事情,状态\n'+''.join(f'[row={i+2}] {i},旧记录,已完成\n' for i in range(100))+'[row=102] new,新记录,待确认\n'
        with patch('feishu.run_json',return_value=({'ok':True,'data':{'annotated_csv':csv}},subprocess.CompletedProcess([],0))):
            records,receipt=self.service.coordinator.read(source,preview=True,limit=3)
        self.assertTrue(receipt['ok']);self.assertEqual(len(records),1)
        self.assertEqual(records[0]['fields']['事情'],'新记录')
        self.assertEqual(receipt['rows_read'],101)
        changed=copy.deepcopy(source['spec']);changed['selection']['filters'][0]['field']='不存在的字段'
        source=self.service.save_source({'spec':changed,'expected_revision':source['revision']},source['id'])
        with patch('feishu.run_json',return_value=({'ok':True,'data':{'annotated_csv':csv}},subprocess.CompletedProcess([],0))):
            records,receipt=self.service.coordinator.read(source,preview=True,limit=3)
        self.assertEqual(records,[]);self.assertTrue(any('缺少筛选字段' in w for w in receipt['warnings']))


    def test_material_budget_reserves_room_for_every_enabled_source(self):
        from reminder_core.inputs.contracts import record
        identities=[]
        for i in range(15):
            path=self.root/f'large-{i}.md';path.write_text('示例')
            identities.append(self.source(path,name=f'来源{i}',purpose='evidence')['id'])
        reader=self.service.coordinator.readers['local.files']
        def read(source,ctx):
            return [record(source,source['id'],'资料'*10000,locator=source['binding']['path'])],[],{}
        with patch.object(reader,'read',side_effect=read):
            bundle=self.service.coordinator.collect()
        included={r['source_id'] for r in bundle['evidence']}
        self.assertEqual(included,set(identities))


    def test_execution_completion_and_acceptance_are_distinct(self):
        from reminder_core.settings import now
        with self.store.connect() as db:
            db.execute("INSERT INTO runtime_runs(id,backend,task_id,status,verification,started_at) VALUES('auto:test','claude','task','completed','not_verified',?)",(now(),))
        source=self.service.save_source({'spec':{'name':'执行结果','connector':'dafeiyu.records','resource':{'collection':'executions'},'purpose':'reference','selection':{'mode':'current'}},'binding':{}})
        result={'records':[{'id':'auto:test','task_id':'task','status':'completed','summary':'本轮结束','outcome_label':'本轮已结束'}],'total':1}
        with patch('reminder_core.execution.service.ExecutionService.list',return_value=result):
            records,receipt=self.service.coordinator.read(source,preview=True)
        self.assertTrue(receipt['ok']);self.assertEqual(records[0]['fields']['verification'],'not_verified')
        self.assertEqual(records[0]['fields']['outcome_label'],'本轮已结束')


    def test_default_directory_scope_and_credential_redaction(self):
        folder=self.root/'docs';folder.mkdir();(folder/'note.md').write_text('保留的资料')
        hidden=folder/'public-access';hidden.mkdir();(hidden/'config.json').write_text('{"secret":"not-source-data"}')
        source=self.source(folder)
        records,receipt=self.service.coordinator.read(source,preview=True)
        self.assertTrue(receipt['ok']);self.assertEqual([r['text'] for r in records],['保留的资料'])
        path=self.root/'credentials.json';path.write_text('{"password":"unit-private-value","TunnelSecret":"unit-tunnel-secret"}')
        records,_=self.service.coordinator.read(self.source(path,parser='json'),preview=True)
        self.assertNotIn('unit-private-value',records[0]['text']);self.assertNotIn('unit-tunnel-secret',records[0]['text'])


if __name__=='__main__': unittest.main()
