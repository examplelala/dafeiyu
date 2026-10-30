"""Self-only Feishu text chat routed through the pet's existing chat/memory API."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import sqlite3
import subprocess
import threading
import time

from .common import DATA, ROOT, read_json, stamp, write_json


def cli_command(profile, args):
    command = ['lark-cli', '--profile', profile, *args]
    if os.name == 'nt':
        return ['wsl.exe', '-d', 'Ubuntu', '-u', 'karl', '--exec', 'bash', '-lc',
                'exec ' + shlex.join(command)]
    return command


def envelope_from(stdout, stderr):
    """Parse the CLI JSON envelope even when wsl.exe prefixes stderr noise."""
    for raw in (stdout, stderr):
        raw = raw or ''
        start = raw.find('{')
        while start != -1:
            try:
                value = json.loads(raw[start:])
            except ValueError:
                start = raw.find('{', start + 1)
                continue
            if isinstance(value, dict):
                return value
            start = raw.find('{', start + 1)
    raise RuntimeError('feishu_reply_unparseable')


class FeishuChatBridge(threading.Thread):
    def __init__(self, pet, stop, on_user, config=None, path=None, run=None, config_path=None):
        super().__init__(daemon=True, name='fish-feishu')
        self.pet, self.stop, self.on_user = pet, stop, on_user
        self.config_path = Path(config_path) if config_path else DATA/'feishu-chat.json'
        self.config = config if config is not None else read_json(self.config_path, {})
        self.enabled = self.config.get('enabled') is True
        self.profile = self.config.get('profile', '')
        self.sender = self.config.get('sender_id', '')
        self.chat = self.config.get('chat_id', '')
        if self.enabled:
            if not isinstance(self.profile, str) or not re.fullmatch(r'[A-Za-z0-9_.-]+', self.profile):
                raise ValueError('飞书小鱼入口配置不完整')
            if self.sender and not re.fullmatch(r'ou_[a-zA-Z0-9]+', self.sender):
                raise ValueError('飞书小鱼入口配置不完整')
            if self.chat and not re.fullmatch(r'oc_[a-zA-Z0-9]+', self.chat):
                raise ValueError('飞书小鱼入口配置不完整')
        self.path = Path(path) if path else DATA/'feishu-chat.sqlite3'
        self.process = None
        self.process_lock = threading.Lock()
        self.state = 'starting' if self.enabled else 'disabled'
        self.last_error = ''
        self._run_cli = run or subprocess.run
        if self.enabled:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with closing(self.connect()) as db, db:
                db.execute('''CREATE TABLE IF NOT EXISTS inbox(
                    message_id TEXT PRIMARY KEY, state TEXT, response TEXT DEFAULT '',
                    receipt TEXT DEFAULT '', error TEXT DEFAULT '', created_at TEXT, updated_at TEXT)''')
                # A crash after handing a message to the model is ambiguous. Do not
                # regenerate it on replay and duplicate native chat history.
                db.execute("UPDATE inbox SET state='unknown' WHERE state='processing'")

    def connect(self):
        return sqlite3.connect(self.path, timeout=5)

    def health(self):
        return {'enabled':self.enabled, 'state':self.state, 'last_error':self.last_error}

    def handle(self, event):
        if not self.enabled or self.stop.is_set() or not isinstance(event, dict):
            return False
        if (event.get('sender_type') != 'user'
                or event.get('chat_type') not in ('p2p', 'group')
                or event.get('message_type') not in ('text', 'post')):
            return False
        if self.chat and event.get('chat_id') != self.chat:
            return False
        if self.sender and event.get('sender_id') != self.sender:
            return False
        mid = event.get('message_id', '')
        if not isinstance(mid, str) or not re.fullmatch(r'om_[a-zA-Z0-9]+', mid):
            return False
        text = event.get('content')
        if not isinstance(text, str) or not text.strip():
            return False
        # 群聊里 @机器人 的占位符（@_user_1 / @昵称）不交给模型。
        for mention in event.get('mentions') or []:
            if not isinstance(mention, dict):
                continue
            key, name = mention.get('key'), mention.get('name')
            tokens = {key, key.lstrip('@') if isinstance(key, str) else None,
                      '@' + name if isinstance(name, str) else None, name}
            for token in tokens:
                if token:
                    text = text.replace(token, ' ')
        text = ' '.join(text.split())
        text = ' '.join(part for part in text.split() if part != '@')
        if not text:
            return False
        if not self.chat or not self.sender:
            # 首次只允许从 1:1 会话绑定，绑定后固定为该会话和该用户。
            if event.get('chat_type') != 'p2p' or not self._bind(event):
                return False
        with closing(self.connect()) as db, db:
            fresh = db.execute('INSERT OR IGNORE INTO inbox(message_id,state,created_at,updated_at) VALUES(?,?,?,?)',
                               (mid,'processing',stamp(),stamp())).rowcount
        if not fresh:
            return False
        self.on_user()
        image = None
        if len(text.strip()) > 2000:
            reply = '这条消息太长啦，请分成每条 2000 字以内再发给小鱼。'
        else:
            try:
                result = self.pet.chat(text.strip())
                reply = result.get('text')
                image = result.get('image')
                if not isinstance(reply, str) or not reply.strip():
                    raise RuntimeError('pet_response_missing')
            except Exception:
                reply = '小鱼这次没能完成回复，请稍后再发一次。你也可以打开电脑上的工作台查看状态。'
        with closing(self.connect()) as db, db:
            db.execute("UPDATE inbox SET state='reply_pending',response=?,updated_at=? WHERE message_id=?",
                       (reply,stamp(),mid))
        if self.stop.is_set():
            return True
        try:
            args = ['im','+messages-reply','--as','bot','--message-id',mid,
                    '--text',reply,'--idempotency-key',hashlib.sha256(('fish:'+mid).encode()).hexdigest()[:40],'--json']
            process = self._run_cli(cli_command(self.profile, args), capture_output=True, text=True,
                encoding='utf-8',errors='replace',timeout=45,
                env=os.environ | {'LARKSUITE_CLI_NO_UPDATE_NOTIFIER':'1','LARKSUITE_CLI_NO_SKILLS_NOTIFIER':'1'},
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
            envelope = envelope_from(process.stdout, process.stderr)
            if process.returncode or envelope.get('ok') is not True:
                raise RuntimeError('feishu_reply_rejected')
            body = envelope.get('data') or {}
            receipt = body.get('message_id') or (body.get('message') or {}).get('message_id')
            if not isinstance(receipt, str) or not receipt.startswith('om_'):
                raise RuntimeError('feishu_reply_receipt_missing')
        except Exception as exc:
            # Keep the already generated answer and avoid retrying an uncertain send.
            self.last_error = type(exc).__name__
            with closing(self.connect()) as db, db:
                db.execute("UPDATE inbox SET state='reply_unknown',error=?,updated_at=? WHERE message_id=?",
                           (self.last_error,stamp(),mid))
        else:
            self.last_error = ''
            with closing(self.connect()) as db, db:
                db.execute("UPDATE inbox SET state='replied',receipt=?,updated_at=? WHERE message_id=?",
                           (receipt,stamp(),mid))
            self.send_meme(mid, image)
        return True

    def meme_dirs(self):
        return [DATA/'pet-home/dsh-pet/pet/main-memes',
                ROOT/'runtime/node_modules/dsh-pet/assets/memes']

    def notify(self, text, key=''):
        """Proactively push one workbench event to the bound 1:1 chat."""
        if not self.enabled or not self.chat or not isinstance(text, str) or not text.strip():
            return False
        args = ['im','+messages-send','--as','bot','--chat-id',self.chat,
                '--text',text.strip()[:1800],'--json']
        if key:
            args += ['--idempotency-key',hashlib.sha256(('fish-event:'+key).encode()).hexdigest()[:40]]
        try:
            process = self._run_cli(cli_command(self.profile, args), capture_output=True, text=True,
                encoding='utf-8',errors='replace',timeout=45,
                env=os.environ | {'LARKSUITE_CLI_NO_UPDATE_NOTIFIER':'1','LARKSUITE_CLI_NO_SKILLS_NOTIFIER':'1'},
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
            envelope = envelope_from(process.stdout, process.stderr)
            if process.returncode or envelope.get('ok') is not True:
                raise RuntimeError('feishu_notify_rejected')
        except Exception as exc:
            self.last_error = type(exc).__name__
            return False
        return True

    def send_meme(self, mid, name):
        """Best effort: attach the same meme the desktop pet picked. Text is already delivered."""
        if not isinstance(name, str) or not name.strip():
            return False
        file = name.strip()
        if not file.lower().endswith('.png'):
            file += '.png'
        if not re.fullmatch(r'[^\\/:*?"<>|]+\.png', file):
            return False
        for directory in self.meme_dirs():
            if not (directory/file).is_file():
                continue
            try:
                process = self._run_cli(cli_command(self.profile,
                    ['im','+messages-reply','--as','bot','--message-id',mid,
                     '--image','./'+file,'--json']),
                    cwd=str(directory), capture_output=True, text=True,
                    encoding='utf-8',errors='replace',timeout=45,
                    env=os.environ | {'LARKSUITE_CLI_NO_UPDATE_NOTIFIER':'1','LARKSUITE_CLI_NO_SKILLS_NOTIFIER':'1'},
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
                envelope_from(process.stdout, process.stderr)
            except Exception:
                return False
            return True
        return False

    def _bind(self, event):
        chat, sender = event.get('chat_id'), event.get('sender_id')
        if not isinstance(chat, str) or not re.fullmatch(r'oc_[a-zA-Z0-9]+', chat):
            return False
        if not isinstance(sender, str) or not re.fullmatch(r'ou_[a-zA-Z0-9]+', sender):
            return False
        self.chat, self.sender = chat, sender
        write_json(self.config_path, {**self.config, 'enabled': True, 'profile': self.profile,
                                      'chat_id': chat, 'sender_id': sender})
        return True

    def close(self):
        # Closing stdin is lark-cli's graceful shutdown contract, including WSL.
        with self.process_lock:
            process = self.process
        if process and process.stdin:
            try:
                process.stdin.close()
            except (OSError, ValueError):
                pass

    def _diagnostics(self, process):
        for line in process.stderr:
            if '[event] ready event_key=im.message.receive_v1' in line:
                self.state = 'listening'
                self.last_error = ''
            elif '[source]' in line and 'connected' in line and 'disconnected' not in line:
                self.state = 'connected'
            elif line.lstrip().startswith('{'):
                try:
                    error = json.loads(line).get('error', {})
                    if error:
                        self.last_error = str(error.get('type', 'event_error'))[:50]
                except (ValueError, AttributeError):
                    pass

    def run(self):
        if not self.enabled:
            return
        while not self.stop.is_set():
            self.state = 'connecting'
            process = None
            try:
                process = subprocess.Popen(cli_command(self.profile,
                    ['event','consume','im.message.receive_v1','--as','bot']),
                    stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                    text=True,encoding='utf-8',errors='replace',bufsize=1,
                    env=os.environ | {'LARKSUITE_CLI_NO_UPDATE_NOTIFIER':'1','LARKSUITE_CLI_NO_SKILLS_NOTIFIER':'1'},
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
                with self.process_lock:
                    self.process = process
                if self.stop.is_set():
                    self.close()
                diagnostic = threading.Thread(target=self._diagnostics,args=(process,),daemon=True)
                diagnostic.start()
                for line in process.stdout:
                    if self.stop.is_set():
                        break
                    try:
                        self.handle(json.loads(line))
                    except (ValueError, TypeError):
                        self.last_error = 'invalid_event'
                    except Exception as exc:
                        self.last_error = type(exc).__name__
                self.close()
                process.wait(timeout=8)
                diagnostic.join(timeout=1)
            except Exception as exc:
                self.last_error = type(exc).__name__
            finally:
                if process:
                    for pipe in (process.stdin,process.stdout,process.stderr):
                        try:
                            pipe.close()
                        except (OSError,ValueError):
                            pass
                with self.process_lock:
                    self.process = None
            if not self.stop.is_set():
                self.state = 'reconnecting'
                self.stop.wait(30)
        self.state = 'stopped'
