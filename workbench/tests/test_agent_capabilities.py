"""Read-only Daxiaojie directory through the real owner-login boundary."""
import http.client
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from serve import Console


class AgentCapabilitiesHttpTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.server = Console(('127.0.0.1', 0), Path(self.temporary.name) / 'test.sqlite3',
                              remote_password='test-password')
        self.server.public_hosts = {'work.example.com'}
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.cleanup)

    def cleanup(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)
        self.temporary.cleanup()

    def request(self, method, path, headers=None, body=None):
        connection = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=5)
        try:
            connection.request(method, path, body, {'Host': 'work.example.com', **(headers or {})})
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            connection.close()

    def login(self):
        status, headers, _ = self.request('POST', '/login',
            {'Content-Type': 'application/x-www-form-urlencoded', 'Origin': 'https://work.example.com'},
            'password=test-password')
        self.assertEqual(status, 303)
        return {'Cookie': headers['Set-Cookie'].split(';')[0]}

    def test_directory_and_assets_require_owner_login(self):
        self.assertEqual(self.request('GET', '/api/agents/daxiaojie/capabilities')[0], 401)
        for asset in ('agent-capabilities.js', 'agent-capabilities.css'):
            status, headers, _ = self.request('GET', '/' + asset)
            self.assertEqual(status, 303)
            self.assertTrue(headers['Location'].startswith('/login'))

    def test_directory_does_not_initialize_or_call_integrations(self):
        headers = self.login()
        with patch.object(self.server, 'local_windows') as windows, \
                patch('app.agent_chat.state') as agent_state, \
                patch('reminder_core.mcp_client.call_tool') as external:
            status, response_headers, body = self.request('GET', '/api/agents/daxiaojie/capabilities', headers)
            self.assertEqual(status, 200)
            self.assertEqual(response_headers['Cache-Control'], 'no-store')
            catalog = json.loads(body)
            self.assertEqual(catalog['agent'], 'daxiaojie')
            ids = [item['id'] for group in catalog['groups'] for item in group['items']]
            self.assertEqual(len(ids), len(set(ids)))
            windows.assert_not_called()
            agent_state.assert_not_called()
            external.assert_not_called()
        # Existing task capabilities keep their own response and semantics.
        status, _, body = self.request('GET', '/api/capabilities', headers)
        self.assertEqual(status, 200)
        self.assertIn('capabilities', json.loads(body))
        for agent in ('bailong', 'inbox'):
            self.assertEqual(self.request('GET', '/api/agents/' + agent + '/capabilities', headers)[0], 404)

    def test_directory_cannot_execute_actions_and_assets_are_served(self):
        headers = self.login()
        headers.update({'X-Reminder-Token': self.server.token,
                        'Origin': 'https://work.example.com', 'Content-Type': 'application/json'})
        self.assertEqual(self.request('POST', '/api/agents/daxiaojie/capabilities', headers, '{}')[0], 404)
        for asset, mime in [('agent-capabilities.js', 'application/javascript'),
                            ('agent-capabilities.css', 'text/css')]:
            status, response_headers, body = self.request('GET', '/' + asset, headers)
            self.assertEqual(status, 200)
            self.assertTrue(response_headers['Content-Type'].startswith(mime))
            self.assertTrue(body)


if __name__ == '__main__':
    unittest.main()
