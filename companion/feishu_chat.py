"""Self-only Feishu text chat routed through the pet's existing chat/memory API."""
from contextlib import closing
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
from core.channels import feishu as feishu_channel
from core.channels.feishu import cli_command, envelope_from
from core.channels.feishu_cards import category, progress_card


class FeishuChatBridge(threading.Thread):
    def __init__(self, pet, stop, on_user, config=None, path=None, run=None, config_path=None,
                 isolated_chat=None, recent_actions=None):
        super().__init__(daemon=True, name='fish-feishu')
        self.pet, self.stop, self.on_user = pet, stop, on_user
        self.recent_actions = recent_actions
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
        self.isolated_chat = isolated_chat
        self.routes = feishu_channel.thread_store({'route_path': self.path}) if self.enabled else None
        self.process = None
        self.action_process = None
        self.action_state = 'starting' if self.enabled else 'disabled'
        self.action_error = ''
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
        return {'enabled':self.enabled, 'state':self.state, 'last_error':self.last_error,
                'card_actions': {'state': self.action_state, 'last_error': self.action_error,
                                 'verified': self.routes.verified_callbacks() if self.routes else 0}}

    def handle(self, event):
        if isinstance(event, dict) and event.get('type') == 'card.action.trigger':
            return self.handle_action(event)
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
            for token in sorted((t for t in tokens if t), key=len, reverse=True):
                if token:
                    text = text.replace(token, ' ')
        text = re.sub(r'(?<!\S)@(?!\S)', '', text).strip()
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
        quoted_ids = [event.get(k) for k in ('reply_to', 'parent_id', 'root_id')]
        route = self.routes.find(quoted_ids, self.chat)
        quoted = any(quoted_ids)
        return self._respond(mid, text, route, quoted)

    def handle_action(self, event):
        """A diagnostic click proves delivery and editing, without selecting a reply."""
        if not self.enabled or self.stop.is_set() or not isinstance(event, dict):
            return False
        if (not self.sender or not self.chat or event.get('operator_id') != self.sender
                or event.get('chat_id') != self.chat or event.get('action_tag') != 'button'):
            return False
        try:
            value = event.get('action_value')
            if isinstance(value, str):
                value = json.loads(value)
        except ValueError:
            return False
        if not isinstance(value, dict):
            return False
        action = value.get('action')
        if isinstance(action, str) and action.startswith('progress:'):
            return self._handle_progress(event.get('message_id'), value)
        if action != 'fish_test_callback':
            return False
        mid, event_id = event.get('message_id'), event.get('event_id')
        if (not isinstance(mid, str) or not re.fullmatch(r'om_[a-zA-Z0-9]+', mid)
                or not isinstance(event_id, str) or not 1 <= len(event_id) <= 200):
            return False
        route = self.routes.find([mid], self.chat)
        if not route or route.get('callback_probe') is not True:
            return False
        if not self.routes.claim_callback(mid, event_id):
            return False
        try:
            feishu_channel.update_card(mid, route['text'], metadata=dict(route, callback_verified=True),
                run=self._run_cli, config={'enabled': True, 'profile': self.profile, 'chat_id': self.chat})
        except Exception as exc:
            self.action_error = type(exc).__name__
            self.routes.finish_callback(mid, self.action_error)
        else:
            self.action_error = ''
            self.routes.finish_callback(mid)
        return True

    def _handle_progress(self, mid, value):
        """Expand, collapse, or page one execution progress card in place."""
        if not isinstance(mid, str) or not re.fullmatch(r'om_[a-zA-Z0-9]+', mid):
            return False
        row = self.routes.find_progress(mid)
        if not row or row['chat_id'] != self.chat:
            return False
        action = value.get('action')
        if action == 'progress:expand':
            fields = {'expanded': 1, 'page': 0}
        elif action == 'progress:collapse':
            fields = {'expanded': 0, 'page': 0}
        elif action == 'progress:page':
            page = value.get('page')
            if type(page) is not int or not 0 <= page <= 100000:
                return False
            fields = {'page': page}
        else:
            return False
        try:
            with self.routes.progress_lock(mid):
                self.routes.update_progress(mid, **fields)
                row = self.routes.find_progress(mid)
                try:
                    entries = json.loads(row['entries'] or '[]')
                except ValueError:
                    entries = []
                card = progress_card(agent=row['agent'], title=row['title'], entries=entries,
                                     state=row['state'], expanded=bool(row['expanded']), page=row['page'],
                                     truncated=bool(row['truncated']), started_at=row['started_at'],
                                     finished_at=row['finished_at'], now_text=stamp(), run_key=row['run_key'])
                feishu_channel.update_card_payload(
                    mid, card, run=self._run_cli,
                    config={'enabled': True, 'profile': self.profile, 'chat_id': self.chat})
        except Exception as exc:
            self.action_error = type(exc).__name__
        else:
            self.action_error = ''
        return True

    def _respond(self, mid, text, route, quoted, reply_to=None):
        metadata = {'kind': 'direct'}
        root_id = ''
        image = None
        if len(text.strip()) > 2000:
            reply = '这条消息太长啦，请分成每条 2000 字以内再发给小鱼。'
        else:
            started = time.time()
            try:
                if quoted and route is None:
                    result = {'text': '这条引用消息尚未关联到新版卡片。请引用对应的新卡片回复；要和小鱼日常聊天，请直接发送消息。'}
                    metadata = {'card_type': 'error', 'isolated': True}
                elif route and (route.get('isolated') or category(route) not in ('direct', 'proactive')):
                    root_id = route['root_id']
                    metadata = dict(route, isolated=True)
                    metadata.pop('callback_probe', None)
                    metadata.pop('callback_verified', None)
                    if route.get('judge_question_id'):
                        for field in ('judge_question', 'judge_options', 'judge_recommendation', 'details'):
                            metadata.pop(field, None)
                        metadata['status'] = 'answer_received'
                    self.routes.save_reply(mid, route, text)
                    if self.isolated_chat is None:
                        result = {'text': '你的回复已保存在这张卡片的记录里。独立问答暂时不可用，请稍后引用卡片重试；这条消息没有进入日常聊天。'}
                    else:
                        result = self.isolated_chat(route, text, mid)
                elif route and category(route) == 'proactive':
                    result = self.pet.chat('我在回复你之前的碎碎念：\n' + route['text'] + '\n\n我的回复：\n' + text)
                else:
                    result = self.pet.chat(text)
                reply = result.get('text')
                image = result.get('image')
                if metadata.get('kind') == 'direct' and self.recent_actions is not None:
                    # This turn created a real task: label the acknowledgement
                    # with the task it belongs to instead of generic daily chat.
                    created = [a for a in self.recent_actions(started)
                               if a.get('card_type') in ('query', 'reminder', 'task')]
                    if created:
                        latest = created[-1]
                        metadata = {'kind': latest['card_type'], 'card_type': latest['card_type'],
                                    'title': latest.get('title', ''), 'task_id': latest.get('id', ''),
                                    'status': 'accepted'}
                if not isinstance(reply, str) or not reply.strip():
                    raise RuntimeError('pet_response_missing')
            except Exception:
                if metadata.get('judge_question_id'):
                    metadata['status'] = 'failed'
                reply = ('这次独立问答没能完成。你的原话已保存在卡片记录里，没有进入日常聊天；请稍后引用卡片重试。'
                         if metadata.get('isolated') else '小鱼这次没能完成回复，请稍后再发一次。你也可以打开电脑上的工作台查看状态。')
        with closing(self.connect()) as db, db:
            db.execute("UPDATE inbox SET state='reply_pending',response=?,updated_at=? WHERE message_id=?",
                       (reply,stamp(),mid))
        if self.stop.is_set():
            return True
        try:
            # Map the user's message too, so replies to either side stay in this scope.
            self.routes.register(mid, self.chat, metadata, root_id)
            receipt = feishu_channel.send_card(
                reply, 'reply:'+mid, metadata=metadata, message_id=reply_to or mid, root_id=root_id or reply_to or mid,
                run=self._run_cli, config={'enabled': True, 'profile': self.profile,
                                          'chat_id': self.chat, 'route_path': self.path}).message_id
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
            if not metadata.get('isolated'):
                self.send_meme(receipt, image)
        return True

    def meme_dirs(self):
        return [DATA/'pet-home/dsh-pet/pet/main-memes',
                ROOT/'runtime/node_modules/dsh-pet/assets/memes']

    def notify(self, text, key=''):
        """Proactively push one workbench event to the bound 1:1 chat."""
        if not self.enabled or not self.chat or not isinstance(text, str) or not text.strip():
            return False
        try:
            feishu_channel.send_card(
                text, key, metadata={'kind': 'proactive'}, run=self._run_cli,
                config={'enabled': True, 'profile': self.profile, 'chat_id': self.chat, 'route_path': self.path})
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
            processes = (self.process, self.action_process)
        for process in processes:
            if process and process.stdin:
                try:
                    process.stdin.close()
                except (OSError, ValueError):
                    pass

    def _diagnostics(self, process, actions=False):
        state_attribute = 'action_state' if actions else 'state'
        error_attribute = 'action_error' if actions else 'last_error'
        for line in process.stderr:
            if '[event] ready event_key=' in line:
                setattr(self, state_attribute, 'listening')
                setattr(self, error_attribute, '')
            elif '[source]' in line and 'connected' in line and 'disconnected' not in line:
                setattr(self, state_attribute, 'connected')
            elif line.lstrip().startswith('{'):
                try:
                    error = json.loads(line).get('error', {})
                    if error:
                        setattr(self, error_attribute, str(error.get('type', 'event_error'))[:50])
                except (ValueError, AttributeError):
                    pass

    def run(self):
        if not self.enabled:
            return
        actions = threading.Thread(target=self._consume, args=('card.action.trigger', True),
                                   daemon=True, name='fish-feishu-callbacks')
        actions.start()
        self._consume('im.message.receive_v1')
        self.close()
        actions.join(timeout=10)

    def _consume(self, event_key, actions=False):
        attribute = 'action_process' if actions else 'process'
        state_attribute = 'action_state' if actions else 'state'
        error_attribute = 'action_error' if actions else 'last_error'
        while not self.stop.is_set():
            setattr(self, state_attribute, 'connecting')
            process = None
            try:
                process = subprocess.Popen(cli_command(self.profile,
                    ['event','consume',event_key,'--as','bot']),
                    stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                    text=True,encoding='utf-8',errors='replace',bufsize=1,
                    env=os.environ | {'LARKSUITE_CLI_NO_UPDATE_NOTIFIER':'1','LARKSUITE_CLI_NO_SKILLS_NOTIFIER':'1'},
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
                with self.process_lock:
                    setattr(self, attribute, process)
                if self.stop.is_set():
                    self.close()
                diagnostic = threading.Thread(target=self._diagnostics,args=(process,actions),daemon=True)
                diagnostic.start()
                for line in process.stdout:
                    if self.stop.is_set():
                        break
                    try:
                        (self.handle_action if actions else self.handle)(json.loads(line))
                    except (ValueError, TypeError):
                        setattr(self, error_attribute, 'invalid_event')
                    except Exception as exc:
                        setattr(self, error_attribute, type(exc).__name__)
                if process.stdin:
                    process.stdin.close()
                process.wait(timeout=8)
                diagnostic.join(timeout=1)
            except Exception as exc:
                setattr(self, error_attribute, type(exc).__name__)
            finally:
                if process:
                    for pipe in (process.stdin,process.stdout,process.stderr):
                        try:
                            pipe.close()
                        except (OSError,ValueError):
                            pass
                with self.process_lock:
                    setattr(self, attribute, None)
            if not self.stop.is_set():
                setattr(self, state_attribute, 'reconnecting')
                self.stop.wait(30)
        setattr(self, state_attribute, 'stopped')
