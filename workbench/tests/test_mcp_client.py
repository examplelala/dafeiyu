"""MCP transport: SSE/JSON parsing, normalization, limits and bridge routing."""
import json
import sys
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from reminder_core import mcp_client as mcp


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get('Content-Length') or 0)
        self.rfile.read(length)
        mode = self.server.mode
        if mode == 'sse':
            body = b'event: message\ndata: ' + self.server.payload + b'\n\n'
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif mode == 'slow':
            time.sleep(0.6)
            self.send_response(200)
            self.end_headers()
        elif mode == 'error':
            self.send_response(500)
            self.end_headers()
        else:
            body = self.server.payload
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    def log_message(self, *args):
        pass


class MCPClientTests(unittest.TestCase):
    def setUp(self):
        # Fixture servers listen on the test host. Production Windows routes
        # WSL services through the bridge, which has its own routing test below.
        direct = patch.object(mcp._wsl, 'on_windows', return_value=False)
        direct.start()
        self.addCleanup(direct.stop)

    def server(self, mode, payload=b'{}'):
        server = ThreadingHTTPServer(('127.0.0.1', 0), _Handler)
        server.mode, server.payload = mode, payload
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return 'http://127.0.0.1:%d/mcp' % server.server_port

    def test_sse_text_json_is_parsed(self):
        text = json.dumps({'docs_entities': [{'title': '秋招'}]}, ensure_ascii=False)
        payload = json.dumps({'result': {'content': [{'type': 'text', 'text': text}]}}).encode()
        url = self.server('sse', payload)
        result = mcp.call_tool(url, 'docx_builtin_search', {'data': {'search_key': 'x'}})
        self.assertEqual(result, {'ok': True, 'data': {'docs_entities': [{'title': '秋招'}]}})

    def test_plain_json_and_plain_text_text(self):
        payload = json.dumps({'result': {'content': [{'type': 'text', 'text': '已登录'}]}}).encode()
        url = self.server('json', payload)
        self.assertEqual(mcp.call_tool(url, 'check_login_status', {}),
                         {'ok': True, 'data': {'text': '已登录'}})

    def test_jsonrpc_error_and_http_error_become_error_dicts(self):
        payload = json.dumps({'error': {'message': '权限不足'}}).encode()
        url = self.server('json', payload)
        self.assertEqual(mcp.call_tool(url, 'x', {}), {'error': '权限不足'})
        url = self.server('error')
        self.assertIn('HTTP 500', mcp.call_tool(url, 'x', {})['error'])

    def test_tool_level_error_uses_message_and_field_violations(self):
        text = json.dumps({'code': 99992402, 'msg': 'field validation failed',
                           'error': {'field_violations': [
                               {'field': 'document_id', 'description': 'the min len is 27'}]}})
        payload = json.dumps({'result': {'isError': True,
                                         'content': [{'type': 'text', 'text': text}]}}).encode()
        result = mcp.call_tool(self.server('json', payload), 'docx_v1_document_rawContent', {})
        self.assertIn('field validation failed', result['error'])
        self.assertIn('document_id', result['error'])

    def test_timeout_and_unreachable_are_reported(self):
        url = self.server('slow')
        self.assertIn('超时', mcp.call_tool(url, 'x', {}, timeout=0.2)['error'])
        self.assertIn('未启动', mcp.call_tool('http://127.0.0.1:1/mcp', 'x', {}, timeout=1)['error'])

    def test_output_is_redacted_and_truncated(self):
        token = 'Bearer ' + 'a' * 40
        result = mcp.limit_result({'ok': True, 'data': {'text': token + '\n' + 'x' * 20000}})
        self.assertNotIn('a' * 40, json.dumps(result, ensure_ascii=False))
        self.assertIn('已截断', json.dumps(result, ensure_ascii=False))

    def test_raw_result_keeps_structure_past_size_cap(self):
        data = {'feeds': [{'id': 'f%d' % i, 'body': 'x' * 500} for i in range(40)]}
        payload = json.dumps({'result': {'content': [
            {'type': 'text', 'text': json.dumps(data, ensure_ascii=False)}]}}).encode()
        url = self.server('json', payload)
        capped = mcp.call_tool(url, 'list_feeds', {})
        self.assertIn('text', capped['data'])
        raw = mcp.call_tool(url, 'list_feeds', {}, raw=True)
        self.assertEqual(raw, {'ok': True, 'data': data})

    def test_windows_bridge_path_uses_wsl_mount(self):
        self.assertEqual(
            mcp._wsl_path(r'F:\dafeiyu\workbench\reminder_core\mcp_bridge.py'),
            '/mnt/f/dafeiyu/workbench/reminder_core/mcp_bridge.py')

    def test_windows_uses_bridge_instead_of_localhost(self):
        payload = {'result': {'content': [{'type': 'text', 'text': 'ok'}]}}
        with patch.object(mcp._wsl, 'on_windows', return_value=True), \
             patch.object(mcp, '_bridge', return_value=payload) as bridge:
            result = mcp.call_tool(mcp.FEISHU, 'docx_builtin_search', {'data': {}})
        self.assertEqual(result, {'ok': True, 'data': {'text': 'ok'}})
        bridge.assert_called_once()
        arguments = bridge.call_args.args[2]
        self.assertTrue(arguments['useUAT'])


if __name__ == '__main__':
    unittest.main()
