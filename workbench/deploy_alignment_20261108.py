"""One-off, guarded Windows deployment for the authorized research batch.

No second console is instantiated. Secrets are only used in memory for login.
Actions stay separate so restart, revision, start and verification are reviewable.
"""
import argparse
import datetime as dt
import http.cookiejar
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import urllib.error
import http.client

BASE = Path(__file__).resolve().parent
ROOT = BASE.parent
TASK = 'd01b15ed-26f9-40c7-b0fe-56d67691f63a'
OUT = ROOT/'output'/'research-alignment-20261108'
PROMPTS = BASE/'prompts'
DB = BASE/'reminder.sqlite3'
LOCAL = 'http://127.0.0.1:8765'
BRIEF = '00_当前进展/2026-11-08_研究链路与当前判断.md'
DELIVERY = '00_当前进展/2026-11-08_研究链路对齐_交付.md'


def emit(value):
    print(json.dumps(value, ensure_ascii=False), flush=True)


def readonly():
    connection = sqlite3.connect(DB.as_uri()+'?mode=ro', uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def process(pid):
    if not pid:
        return None
    command = f'Get-CimInstance Win32_Process -Filter "ProcessId = {int(pid)}" | Select-Object ProcessId,ParentProcessId,ExecutablePath,CommandLine | ConvertTo-Json -Compress'
    result = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', command],
                            capture_output=True, text=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise RuntimeError('Windows process identity lookup failed')
    return json.loads(result.stdout) if result.stdout.strip() else None


def get(url, opener=None):
    request = opener.open if opener else urllib.request.urlopen
    with request(url, timeout=20) as response:
        return response.status, response.read()


def inspect():
    state = json.loads((BASE/'console-runtime.json').read_text('utf-8-sig'))
    owner = process(state['pid'])
    expected = str(BASE/'serve.py').lower()
    if not owner or expected not in owner['CommandLine'].lower() or Path(owner['ExecutablePath']).stem.lower() not in ('python', 'pythonw'):
        raise RuntimeError('Console process identity changed; refusing restart')
    tunnel = process(state.get('named_tunnel_pid'))
    if tunnel and (tunnel['ParentProcessId'] != state['pid'] or
                   'cloudflared' not in tunnel['ExecutablePath'].lower() or
                   str(BASE/'public-access'/'tunnel.yml').lower() not in tunnel['CommandLine'].lower()):
        raise RuntimeError('Named tunnel identity changed; refusing restart')
    with readonly() as connection:
        active = {}
        for table in ('auto_tasks', 'runtime_runs', 'work_tasks', 'runs'):
            active[table] = [dict(r) for r in connection.execute('SELECT id,status FROM '+table+" WHERE status IN ('running','waiting_user')")]
        task = dict(connection.execute('SELECT * FROM auto_tasks WHERE id=?', (TASK,)).fetchone())
    if any(active.values()):
        raise RuntimeError('Active work exists; refusing restart: '+json.dumps(active))
    status, payload = get(LOCAL+'/api/state?view=auto')
    if status != 200 or 'auto' not in json.loads(payload):
        raise RuntimeError('Console health check failed')
    return state, owner, tunnel, task


def restart():
    state, owner, tunnel, task = inspect()
    OUT.mkdir(parents=True, exist_ok=True)
    backup = OUT/('state-before-'+dt.datetime.now().strftime('%H%M%S')+'.sqlite3')
    with readonly() as source, sqlite3.connect(backup) as target:
        source.backup(target)
    (OUT/'task-before.json').write_text(json.dumps(task, ensure_ascii=False, indent=2), encoding='utf-8')
    for pid in ([tunnel['ProcessId']] if tunnel else []) + [owner['ProcessId']]:
        result = subprocess.run(['taskkill.exe', '/PID', str(pid), '/F'], capture_output=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)
        if result.returncode and process(pid):
            raise RuntimeError('Could not stop verified deployment process')
    pythonw = Path(sys.executable).with_name('pythonw.exe')
    env = os.environ | {'PYTHONIOENCODING': 'utf-8', 'PYTHONUTF8': '1'}
    with (OUT/'console.stdout.log').open('ab') as stdout, (OUT/'console.stderr.log').open('ab') as stderr:
        child = subprocess.Popen([str(pythonw), '-u', str(BASE/'serve.py'), '--no-browser'], cwd=BASE,
                                 env=env, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
                                 creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
    deadline = time.monotonic()+30
    while time.monotonic() < deadline:
        try:
            status, payload = get(LOCAL+'/api/auto/'+TASK)
            current = json.loads(payload)['task']
            runtime = json.loads((BASE/'console-runtime.json').read_text('utf-8-sig'))
            if status == 200 and 'judge_context_paths' in current and runtime['pid'] == child.pid:
                emit({'restarted': True, 'pid': child.pid, 'backup': str(backup), 'active_tasks_before': 0})
                return
        except (OSError, ValueError, KeyError):
            pass
        time.sleep(.5)
    raise RuntimeError('Restart health check timed out; inspect deployment logs')


def manager():
    sys.path[:0] = [str(BASE), str(ROOT)]
    from store import Store
    from reminder_core.autocontinue import AutoContinue
    return AutoContinue(Store(DB))


def configure():
    auto = manager()
    task = auto.get(TASK)
    if task['status'] not in ('completed', 'paused') or task['rounds'] != 5:
        raise RuntimeError('Expected stopped original five-round batch')
    expected = Path('F:/hema/project/claude-web/workspace/论文_D2Diag_蒸馏式即时认知诊断').resolve()
    if Path(task['cwd']).resolve() != expected:
        raise RuntimeError('Research working directory changed')
    OUT.mkdir(parents=True, exist_ok=True)
    archive = OUT/'task-before-configure.json'
    if not archive.exists():
        archive.write_text(json.dumps(task, ensure_ascii=False, indent=2), encoding='utf-8')
    brief = expected/BRIEF
    if not brief.exists():
        with brief.open('x', encoding='utf-8') as stream:
            stream.write((PROMPTS/'paper-alignment-20261108-brief-seed.md').read_text('utf-8'))
    fields = {
        'title': '论文推进 · 问题—动机—方法对齐 · 2026-11-08',
        'prompt': (PROMPTS/'paper-alignment-20261108-initial.txt').read_text('utf-8'),
        'continuation': (PROMPTS/'paper-alignment-20261108-continue.txt').read_text('utf-8'),
        'judge_prompt': (PROMPTS/'paper-alignment-20261108-judge.txt').read_text('utf-8'),
        'judge_context_paths': [BRIEF, DELIVERY, '00_当前进展/2026-11-08_双角色论文推进_交付.md'],
    }
    revised = auto.configure(TASK, fields)
    from core.contracts import InvocationContext
    from core.infrastructure.conversations import ConversationRepository
    from reminder_core.settings import now
    conversations = ConversationRepository(auto.store, now)
    user_messages = [
        ('alignment-user-requirements-20261108', '那么我其实还需要这个审判者有能够主动提出见解的能力，我目前论文最核心的问题其实是“故事的合理性，解决问题的方法，解决的问题本身是什么”这三点没有对齐，导致完整的链路链接不起来。如果说目前流程是跑通的，那么可以再增加轮次并且调整审判者的提示词，理解吗。还有就是理论上这个最新的AI任务在审判者不确定的时候会给我的飞书的小鱼发送选择吗，结果我看页面上显示有选择，但是我飞书小鱼没有收到（应该是有对应的AI任务通知的卡片，好像是已经有这种卡片了），总归你先帮忙分析这个问题，以及给出前面的解决论文核心问题的方案'),
        ('alignment-user-approval-20261108', '可以的，开始执行修复和推进吧'),
    ]
    for request_id, text in user_messages:
        conversations.record(InvocationContext('codex', request_id=request_id, conversation_id='fish:task:'+TASK), 'user', text)
    assert revised['session_id'] == task['session_id'] and revised['max_rounds'] == task['max_rounds']
    emit({'configured': True, 'task_id': TASK, 'session_preserved': True, 'rounds': revised['rounds'],
          'judge_state': revised['judge_state'], 'judge_prompt_characters': len(revised['judge_prompt']),
          'fixed_context_paths': json.loads(revised['judge_context_paths'])})


def start():
    auto = manager()
    task = auto.get(TASK)
    if task['status'] == 'running' and task['batch_start_round'] == 5 and task['max_rounds'] == 15:
        emit({'already_started': True, 'task_id': TASK})
        return
    if task['rounds'] != 5 or not task['judge_prompt'] or task['judge_state'] not in ('pending', 'error'):
        raise RuntimeError('Task revision is not ready; refusing unreviewed execution')
    resume_review = task['max_rounds'] == 15 and task['batch_start_round'] == 5
    if not resume_review and task['max_rounds'] != 5:
        raise RuntimeError('Unexpected batch budget; refusing to add execution rounds')
    # Use the authenticated live console start endpoint; it owns worker launch.
    status, html = get(LOCAL+'/')
    match = re.search(rb'<meta name="reminder-token" content="([^"]+)"', html)
    if not match:
        # Read the actual token header used by the page without logging it.
        match = re.search(rb'<meta[^>]+name="csrf-token"[^>]+content="([^"]+)"', html)
    if not match:
        raise RuntimeError('Console CSRF token element changed')
    body = {'task_id': TASK} if resume_review else {'task_id': TASK, 'rounds': 10}
    request = urllib.request.Request(LOCAL+'/api/auto/start',
        data=json.dumps(body).encode('utf-8'),
        headers={'Content-Type': 'application/json', 'X-Reminder-Token': match[1].decode()}, method='POST')
    with urllib.request.urlopen(request, timeout=20) as response:
        result = json.load(response)
    started = result['task']
    assert started['max_rounds'] == 15 and started['batch_start_round'] == 5
    (OUT/'started.json').write_text(json.dumps({'task_id':TASK, 'started_at':started['updated_at'], 'max_rounds':15, 'batch_start_round':5}, ensure_ascii=False), encoding='utf-8')
    emit({'started': True, 'task_id': TASK, 'status': started['status'], 'authorized_batch_rounds': 10, 'resumed_review':resume_review,
          'judge_state': started['judge_state'], 'worker_launch_requested': True})


def notify():
    auto = manager()
    task = auto.get(TASK)
    if task['batch_start_round'] != 5 or task['max_rounds'] != 15:
        raise RuntimeError('Expected authorized new batch before announcing it')
    from core.contracts import MessageIntent
    from core.infrastructure.messaging_repository import SqliteMessages
    from reminder_core.settings import now
    key = 'paper-alignment-launched-20261108:'+TASK
    text = '论文新批次已启动，最多新增10轮。\n\n评判者将主动对齐“问题是什么—为何值得解决—方法为何对症—如何验证”，先重审再推进；不默认转E1。最后一轮也可发送选择问题，回答不会自动追加轮数。'
    # Keep this launch note in the same task conversation; no fake question.
    intent = MessageIntent(key, 'feedback', task['title'], text, ('web', 'feishu'), source='agent-launch',
                           task_id=TASK, run_id='auto:'+task['judge_last_turn'],
                           conversation_id='fish:task:'+TASK, url=LOCAL+'/?view=auto&task='+TASK)
    message_id = SqliteMessages(auto.store, now).publish(intent)
    from reminder_core.notifier import NotificationDispatcher
    from reminder_core.repository import TaskRepository
    NotificationDispatcher(TaskRepository(auto.store)).flush(limit=5)
    with auto.store.connect() as connection:
        row = connection.execute("SELECT status,attempts,error,receipt FROM message_deliveries WHERE message_id=? AND channel='feishu'", (message_id,)).fetchone()
    emit({'launch_notification': dict(row) | {'receipt': bool(row['receipt'])}})


def verify():
    with readonly() as connection:
        task = dict(connection.execute('SELECT * FROM auto_tasks WHERE id=?', (TASK,)).fetchone())
        review = connection.execute('SELECT decision,state,summary,error,started_at,finished_at FROM agent_reviews WHERE task_id=? ORDER BY rowid DESC LIMIT 1', (TASK,)).fetchone()
        turns = [dict(r) for r in connection.execute('SELECT round,status,started_at,finished_at FROM auto_turns WHERE task_id=? ORDER BY round DESC LIMIT 2', (TASK,))]
    result = {k: task[k] for k in ('id','title','status','rounds','max_rounds','batch_start_round','judge_state','worker_pid','child_pid','updated_at','finish_reason','error')}
    result['latest_review'] = dict(review) if review else None
    result['latest_turns'] = turns
    result['local_console_status'] = get(LOCAL+'/api/auto/'+TASK)[0]
    emit(result)


def verify_public():
    config = json.loads((BASE/'public-access'/'config.json').read_text('utf-8-sig'))
    domain = sorted(config['hosts'])[0]
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    status, login = get('https://'+domain+'/login', opener)
    password = (BASE/'remote-access.key').read_text('utf-8').strip()
    request = urllib.request.Request('https://'+domain+'/login',
        data=urllib.parse.urlencode({'password':password}).encode(), method='POST')
    with opener.open(request, timeout=30) as response:
        html = response.read().decode('utf-8')
        authenticated = response.status == 200 and response.url.rstrip('/') == 'https://'+domain and '大肥鱼' in html
    histories = {}
    for module in ('claude', 'codex'):
        history_status, history = get('https://'+domain+'/api/history/'+module+'/sessions?limit=1', opener)
        histories[module] = {'status': history_status, 'json_valid': isinstance(json.loads(history), dict)}
    manager_status, manager_page = get('https://wbm.'+domain+'/', opener)
    emit({'public_login':authenticated, 'history_apis':histories,
          'workbuddy_manager_status':manager_status, 'manager_link_in_console':'https://wbm.'+domain+'/' in html})
    if not authenticated or any(h['status'] != 200 for h in histories.values()) or manager_status != 200:
        raise RuntimeError('Public deployment verification incomplete')


def diagnose_public():
    domain = sorted(json.loads((BASE/'public-access'/'config.json').read_text('utf-8-sig'))['hosts'])[0]
    proxies = {}
    for key, value in urllib.request.getproxies().items():
        if key in ('http', 'https', 'all'):
            parsed = urllib.parse.urlsplit(value)
            proxies[key] = {'host': parsed.hostname, 'port': parsed.port}
    try:
        status, payload = get('https://'+domain+'/login')
        emit({'public_status':status, 'proxies':proxies})
    except urllib.error.HTTPError as error:
        emit({'public_status':error.code, 'response_headers':{key:value for key,value in error.headers.items()
              if key.lower() in ('server','content-type','x-mitmproxy-blocked-reason')},
              'body_excerpt':error.read(350).decode('utf-8',errors='replace'), 'proxies':proxies})
    connection = http.client.HTTPConnection('127.0.0.1', 8765, timeout=20)
    try:
        connection.request('GET', '/login', headers={'Host':domain})
        response = connection.getresponse()
        body = response.read()
        login_status = response.status
        password = (BASE/'remote-access.key').read_text('utf-8').strip()
        connection.request('POST','/login', urllib.parse.urlencode({'password':password}),
                           {'Host':domain,'Content-Type':'application/x-www-form-urlencoded'})
        response = connection.getresponse()
        cookie = response.getheader('Set-Cookie','').split(';',1)[0]
        authenticated = response.status == 303 and bool(cookie)
        response.read()
        histories = {}
        for module in ('claude','codex'):
            connection.request('GET','/api/history/'+module+'/sessions?limit=1',headers={'Host':domain,'Cookie':cookie})
            response = connection.getresponse()
            history_status = response.status
            payload = json.loads(response.read())
            histories[module] = {'status':history_status,'json_valid':isinstance(payload,dict)}
        manager_status, _ = get('http://127.0.0.1:17864/')
        emit({'origin_public_host_login_page':login_status,'origin_password_login':authenticated,
              'origin_history_apis':histories,'local_workbuddy_manager_status':manager_status})
    finally:
        connection.close()


if __name__ == '__main__':
    if os.name != 'nt':
        raise SystemExit('This deployment script must run on Windows')
    sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('inspect','restart','configure','start','notify','verify','verify-public','diagnose-public'))
    action = parser.parse_args().action
    if action == 'inspect':
        runtime, owner, tunnel, task = inspect()
        emit({'process_identity_verified':True, 'console_pid':owner['ProcessId'], 'tunnel_owned_by_console':bool(tunnel),
              'active_tasks':0, 'task_status':task['status'], 'task_rounds':task['rounds']})
    else:
        globals()[action.replace('-', '_')]()
