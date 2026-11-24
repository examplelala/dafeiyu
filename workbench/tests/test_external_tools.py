"""External Fish tools: schemas, write guards, job tracker and mail."""
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import feishu
from app import external_tools as ext
from core.contracts import InvocationContext


HEADER = ('[row=1]序号,公司,类型,批次,Base 城市,投递岗位,投递时间,一面时间,一面结果,'
          '二面时间,二面结果,三面时间,三面结果,Offer,当前状态,备注')
OPPO = '[row=2]1,OPPO,互联网,,成都,后端开发,2026/8/8,2026/8/14,通过,,通过,,通过,是,已获 Offer,旧备注'
BANK = '[row=3]2,兴业银行,银行,,成都,金融科技,2026/8/1,,,,,,,面试中,等一面'
NOTE = '[row=4]说明：本表自科大讯飞起记录，序号已重排。'
RAW = '\n'.join((HEADER, OPPO, BANK, NOTE))


class ExternalToolTests(unittest.TestCase):
    def setUp(self):
        self.specs = {item[0]: item for item in ext.tools()}

    def call(self, name, args, key='k', user_text=None):
        # Simulate the trusted text attached by Application.chat, not model args.
        text = args.get('user_quote', '') if user_text is None else user_text
        ctx = InvocationContext('fish', user_text=text)
        return self.specs[name][4](args, ctx, key)

    def test_all_external_tools_are_declared(self):
        self.assertEqual(set(self.specs), set(ext.READ_ONLY) | {
            'feishu_bitable_write', 'feishu_share', 'feishu_import_markdown',
            'feishu_task_reminder', 'update_job_tracker', 'xhs_interact', 'xhs_publish'})
        for name, item in self.specs.items():
            schema = item[2]
            self.assertIsInstance(schema, dict)
            if name not in ext.READ_ONLY:
                self.assertIn('user_quote', schema, name)

    def test_write_tools_refuse_missing_user_quote_without_network(self):
        with patch.object(ext.mcp, 'call_tool') as call:
            for name in self.specs:
                if name in ext.READ_ONLY:
                    continue
                with self.assertRaises(ValueError, msg=name):
                    self.call(name, {})
            call.assert_not_called()

    def test_read_tools_forward_real_arguments(self):
        with patch.object(ext.mcp, 'call_tool', return_value={'ok': True, 'data': {}}) as call:
            self.call('feishu_search_docs', {'query': '秋招', 'count': 3})
            self.assertEqual(call.call_args.args[:3],
                             (ext.mcp.FEISHU, 'docx_builtin_search',
                              {'data': {'search_key': '秋招', 'count': 3}}))
            self.call('feishu_read_doc', {'document_id': 'doc1'})
            self.assertEqual(call.call_args.args[:3],
                             (ext.mcp.FEISHU, 'docx_v1_document_rawContent',
                              {'path': {'document_id': 'doc1'}}))
            self.call('xhs_read', {'operation': 'feed', 'feed_id': 'f1', 'xsec_token': 't1'})
            self.assertEqual(call.call_args.args[0], ext.mcp.XHS)
            self.assertEqual(call.call_args.args[1], 'get_feed_detail')

    def test_write_tools_reject_fabricated_user_quotes_before_any_external_call(self):
        with patch.object(ext.mcp, 'call_tool') as call, \
             patch.object(feishu, 'tracker_raw') as tracker, \
             patch.object(feishu, 'write_task_reminder') as reminder:
            for name in self.specs.keys() - ext.READ_ONLY:
                with self.subTest(tool=name), self.assertRaises(ValueError):
                    self.call(name, {'user_quote': '请点赞并发布'}, user_text='只帮我概括这篇笔记')
            call.assert_not_called()
            tracker.assert_not_called()
            reminder.assert_not_called()

    def test_share_uses_document_types_and_forwards_valid_docx_permission(self):
        schema = self.specs['feishu_share'][2]
        self.assertTrue({'docx', 'sheet', 'wiki', 'bitable'} <= set(schema['type']['enum']))
        self.assertNotIn('user', schema['type']['enum'])
        with patch.object(ext.mcp, 'call_tool', return_value={'ok': True, 'data': {}}) as call:
            self.call('feishu_share', {'token': 'doc1', 'type': 'docx',
                                      'member_type': 'email', 'member_id': 'reader@example.com',
                                      'perm': 'view', 'user_quote': '把这个文档分享给读者'})
        self.assertEqual(call.call_args.args[:3],
                         (ext.mcp.FEISHU, 'drive_v1_permissionMember_create', {
                             'path': {'token': 'doc1'},
                             'params': {'type': 'docx', 'need_notification': True},
                             'data': {'member_type': 'email', 'member_id': 'reader@example.com',
                                      'perm': 'view'}}))

    def test_share_rejects_invalid_document_type_without_network(self):
        with patch.object(ext.mcp, 'call_tool') as call:
            with self.assertRaises(ValueError):
                self.call('feishu_share', {'token': 'doc1', 'type': 'user',
                                          'member_type': 'email', 'member_id': 'reader@example.com',
                                          'perm': 'view', 'user_quote': '分享文档'})
            call.assert_not_called()

    def test_update_job_tracker_writes_only_named_cells_and_verifies(self):
        after = RAW.replace('旧备注', '新备注')
        with patch.object(feishu, 'tracker_raw', side_effect=[RAW, after]), \
             patch.object(feishu, 'set_cells') as write, \
             patch.object(feishu, 'insert_sheet_row') as insert:
            result = self.call('update_job_tracker', {
                'row': 2, 'note': '新备注', 'user_quote': '把 OPPO 的备注改成新备注'})
        write.assert_called_once_with([{'range': 'P2', 'values': ['新备注']}])
        insert.assert_not_called()
        self.assertTrue(result['data']['verified'])
        self.assertEqual(result['data']['row'], 2)

    def test_update_job_tracker_rejects_ambiguous_company(self):
        duplicate = RAW + '\n[row=5]3,OPPO,互联网,,成都,后端开发,,,,,,,,待补充,'
        with patch.object(feishu, 'tracker_raw', return_value=duplicate):
            with self.assertRaises(ValueError) as caught:
                self.call('update_job_tracker', {
                    'company': 'OPPO', 'status': '已挂', 'user_quote': 'OPPO 挂了'})
        self.assertIn('多行', str(caught.exception))

    def test_update_job_tracker_creates_before_instruction_row(self):
        after = RAW.replace(NOTE, '[row=4]3,新公司,国企,,成都,开发,,,,,,,,待补充,新记录\n' + NOTE)
        with patch.object(feishu, 'tracker_raw', side_effect=[RAW, after]), \
             patch.object(feishu, 'set_cells') as write, \
             patch.object(feishu, 'insert_sheet_row') as insert:
            result = self.call('update_job_tracker', {
                'create': True, 'company': '新公司', 'type': '国企', 'city': '成都',
                'position': '开发', 'user_quote': '把新公司加进投递表'})
        insert.assert_called_once_with(4)
        write.assert_called_once()
        self.assertEqual(write.call_args.args[0][0]['range'], 'A4:P4')
        self.assertEqual(result['data']['serial'], '3')

    def test_read_job_tracker_skips_header_and_filters(self):
        with patch.object(feishu, 'tracker_raw', return_value=RAW):
            result = self.call('read_job_tracker', {'company': 'OPPO'})
        self.assertEqual([row['row'] for row in result['data']['rows']], [2])

    def test_read_mail_truncates_body_and_stays_read_only(self):
        stdout = json.dumps({'emails': [{'subject': '周报', 'body': 'x' * 2000}],
                             'complete': True})
        proc = MagicMock(returncode=0, stdout=stdout, stderr='')
        with patch.object(ext._wsl, 'shell', return_value=['bash', '-lc', 'mail']), \
             patch.object(ext.subprocess, 'run', return_value=proc) as run:
            result = self.call('read_mail', {'mode': 'latest', 'limit': 1,
                                             'include_body': True})
        self.assertTrue(result['ok'])
        body = result['data']['emails'][0]['body']
        self.assertLessEqual(len(body), ext.MAX_MAIL_CHARS + 1)
        command = run.call_args.args[0]
        self.assertNotIn('send', ' '.join(command))

    def test_xhs_search_projects_feeds_and_keeps_ids(self):
        feeds = [{'id': 'f1', 'xsecToken': 't1',
                  'noteCard': {'type': 'normal', 'displayTitle': '秋招',
                               'user': {'nickname': '小明'},
                               'interactInfo': {'likedCount': '9', 'commentCount': '2',
                                                'collectedCount': '3'}}}]
        with patch.object(ext.mcp, 'call_tool',
                          return_value={'ok': True,
                                        'data': {'feeds': feeds, 'count': 1}}) as call:
            result = self.call('xhs_read', {'operation': 'search', 'keyword': '秋招'})
        self.assertTrue(call.call_args.kwargs['raw'])
        self.assertEqual(result['data']['count'], 1)
        self.assertEqual(result['data']['feeds'], [{
            'feed_id': 'f1', 'xsec_token': 't1', 'title': '秋招', 'type': 'normal',
            'author': '小明', 'likes': '9', 'comments': '2', 'collected': '3'}])

    def test_task_reminder_requires_timezone_and_reports_readback(self):
        with self.assertRaises(ValueError):
            self.call('feishu_task_reminder', {
                'summary': '交表', 'description': '记得交表', 'due': '2026-11-20T09:00:00',
                'user_quote': '二十号九点提醒我交表'})
        with patch.object(feishu, 'write_task_reminder',
                          return_value={'ok': True, 'guid': 'g1'}) as create:
            result = self.call('feishu_task_reminder', {
                'summary': '交表', 'description': '记得交表',
                'due': '2026-11-20T09:00:00+08:00', 'user_quote': '二十号九点提醒我交表'})
        self.assertEqual(result['data']['guid'], 'g1')
        self.assertEqual(create.call_args.args[3], 'k')


if __name__ == '__main__':
    unittest.main()
