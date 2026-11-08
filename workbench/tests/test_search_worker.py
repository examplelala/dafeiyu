"""Exercise real subprocess boundaries with local adapters, never live search."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parents[2])]
from reminder_core.web_search import search_public


class SearchWorkerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)/'adapter.py'
        self.args = {'query': '公开信息', 'count': 3, 'freshness': None, 'site': None}

    def adapter(self, source):
        self.path.write_text(source, encoding='utf-8')

    def search(self, **args):
        return search_public(self.args | args, module_path=self.path, timeout=4)

    def test_legacy_adapter_is_supported_without_silently_losing_filters(self):
        self.adapter('''def web_search(query, count=8):
 print('adapter diagnostic')
 return ([{'title':'结果','url':'https://example.com/1','snippet':query}], 'local test')
''')
        result=self.search(site='example.com',freshness='day')
        self.assertIn('site:example.com',result['results'][0]['snippet'])
        self.assertTrue(result['warnings'])

    def test_current_signature_gets_fresh_search_and_filter_arguments(self):
        self.adapter('''import json
def web_search(query,count=8,freshness=None,site=None,fresh=False):
 return ([{'title':'结果','url':'https://example.com/1','snippet':json.dumps([count,freshness,site,fresh])}], 'local test', {'freshness_enforced':True})
''')
        result=self.search(site='example.com',freshness='week')
        self.assertEqual(json.loads(result['results'][0]['snippet']),[3,'week','example.com',True])

    def test_chinese_query_and_results_cross_the_process_boundary_unchanged(self):
        self.adapter('''def web_search(query,count=8):
 return ([{'title':'中文标题','url':'https://example.com/','snippet':query}], '中文搜索')
''')
        result = self.search(query='德邦基金 校园招聘 成都')
        self.assertEqual(result['results'][0]['title'], '中文标题')
        self.assertEqual(result['results'][0]['snippet'], '德邦基金 校园招聘 成都')
        self.assertEqual(result['engine'], '中文搜索')

    def test_irrelevant_and_stale_results_cannot_be_treated_as_new_evidence(self):
        for engine in ('Bing RSS (low relevance 0%)','Bing (stale)'):
            self.adapter("def web_search(query,count=8):\n return ([{'url':'https://example.com'}],"+repr(engine)+")\n")
            with self.assertRaisesRegex(ValueError,'可靠'):
                self.search()

    def test_site_filter_and_http_links_are_enforced_after_adapter_returns(self):
        self.adapter('''def web_search(query,count=8):
 return ([{'url':'https://notexample.com/1'},{'url':'file:///private'}, {'url':'https://user:secret@example.com/'}], 'local test')
''')
        with self.assertRaisesRegex(ValueError,'符合条件'):
            self.search(site='example.com')

    def test_adapter_failure_does_not_expose_its_private_diagnostics(self):
        self.adapter("def web_search(query,count=8):\n raise RuntimeError('private-proxy-password')\n")
        with self.assertRaises(ValueError) as caught:
            self.search()
        self.assertNotIn('private',str(caught.exception))

    def test_expired_chat_budget_does_not_launch_a_process(self):
        self.adapter('def web_search(query,count=8): return ([],"test")')
        with patch('reminder_core.web_search.subprocess.Popen') as process:
            with self.assertRaisesRegex(ValueError,'未执行'):
                search_public(self.args,module_path=self.path,budget_seconds=0)
        process.assert_not_called()

    def test_timeout_stops_worker_and_child_process(self):
        marker=Path(self.temp.name)/'pids.json'
        self.adapter('''import json,os,subprocess,sys,time
from pathlib import Path
def web_search(query,count=8):
 child=subprocess.Popen([sys.executable,'-c','import time;time.sleep(120)'])
 Path(__file__).with_name('pids.json').write_text(json.dumps([os.getpid(),child.pid]))
 time.sleep(120)
 return ([], 'test')
''')
        with self.assertRaisesRegex(ValueError,'已停止'):
            search_public(self.args,module_path=self.path,timeout=1.5)
        self.assertTrue(marker.exists(),'worker must have started its child before timeout')
        for pid in json.loads(marker.read_text()):
            if os.name=='nt':
                import ctypes
                kernel=ctypes.windll.kernel32
                kernel.OpenProcess.restype=ctypes.c_void_p
                handle=kernel.OpenProcess(0x100000,False,pid)
                if handle:
                    kernel.WaitForSingleObject.argtypes=[ctypes.c_void_p,ctypes.c_uint]
                    kernel.CloseHandle.argtypes=[ctypes.c_void_p]
                    try:self.assertNotEqual(kernel.WaitForSingleObject(handle,0),258)
                    finally:kernel.CloseHandle(handle)
            else:
                status=Path('/proc')/str(pid)/'stat'
                try:
                    state = status.read_text().split()[2]
                except FileNotFoundError:
                    state = None
                self.assertIn(state, (None, 'Z'), f'process {pid} survived timeout')


if __name__=='__main__':unittest.main()
