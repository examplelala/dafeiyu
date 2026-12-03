import json,os,subprocess,tempfile,unittest
from pathlib import Path
SCRIPT=Path(__file__).resolve().parents[1]/'tools/antigravity_cli.sh'
@unittest.skipIf(os.name == 'nt', 'WSL shell launcher is tested in the WSL runtime')
class AntigravityLauncherTests(unittest.TestCase):
    def test_service_without_shell_proxy_resolves_gateway_and_preserves_args(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);ip=root/'ip';ip.write_text('#!/bin/sh\nprintf "default via 172.20.0.1 dev eth0\\n"\n');ip.chmod(0o700)
            cli=root/'agy';cli.write_text('#!/bin/sh\nprintf "%s\\n" "$HTTPS_PROXY" "$NO_PROXY" "$1" "$2"\n');cli.chmod(0o700)
            env={k:v for k,v in os.environ.items() if 'proxy' not in k.lower()};env.update(PATH=str(root)+':/usr/bin:/bin',ANTIGRAVITY_CLI=str(cli))
            result=subprocess.check_output(['bash',str(SCRIPT),'-p','hello world'],env=env,text=True).splitlines()
            self.assertEqual(result[0],'http://172.20.0.1:7897');self.assertIn('127.0.0.1',result[1]);self.assertEqual(result[2:],['-p','hello world'])
    def test_existing_https_proxy_is_kept(self):
        with tempfile.TemporaryDirectory() as folder:
            cli=Path(folder)/'agy';cli.write_text('#!/bin/sh\nprintf "%s" "$HTTPS_PROXY"\n');cli.chmod(0o700)
            env=os.environ|{'ANTIGRAVITY_CLI':str(cli),'HTTPS_PROXY':'http://existing.example:1234'}
            self.assertEqual(subprocess.check_output(['bash',str(SCRIPT)],env=env,text=True),'http://existing.example:1234')
