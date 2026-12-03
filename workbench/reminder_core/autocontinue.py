"""End-of-turn continuation in one persistent Claude session; no new framework dependencies."""
from __future__ import annotations

from core.infrastructure.runtime_repository import SqliteRunRepository, runtime

import datetime as dt
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time
import uuid

from store import Store, execution_lock
from .settings import BASE, TZ, now, parse_time
from .model_adapter import claude_environment, claude_executable
from .model_fallback import ModelFallback, model_chain, can_fallback
from .execution.events import Recorder, CliEvidence
from core.execution import ResultVerifier
from core.contracts import RunResult

MODEL = "cn:deepseek-v4.1-flash"
CONTINUE = "继续推进原定目标。先检查上一轮实际进展，选择下一项有价值的工作并执行；不要重复已完成的工作。结束时简述本轮产物和下一步。遇到阻塞先尝试解决，或推进其他可执行部分；不得编造实验结果或引用。"
DEFAULT_ROUNDS = 5


def turn_prompt(task):
    from .research import is_research, instructions
    research_prompt = instructions(task) if is_research(task) else ''
    if task.get('judge_enabled'):
        directive = task.get('judge_next_prompt') or '按照原始目标完成第一轮工作，交付实际产物、验证证据、未解决的问题。'
        prompt = (task['prompt'] + '\n\n[执行者本轮要求]\n'
                  f"本批第 {task['rounds'] - task.get('batch_start_round', 0)}/{task['max_rounds'] - task.get('batch_start_round', 0)} 轮。"
                  '每轮结束后由独立评判者检查并组织下一轮指令；需要用户决策时由系统暂停并发卡片。'
                  '本轮只执行已获授权的工作，不自行更改目标、轮数或评判规则。'
                  '报告实际产物路径、验证结果、限制与待决问题，不把自述等同于验收通过。\n'
                  '[用户保存的续跑要求]\n' + task['continuation'] +
                  '\n\n[评判者给执行者的本轮指令]\n' + directive)
        if task.get('user_feedback'):
            prompt += '\n\n[用户最新原话，优先于模型建议]\n' + json.dumps(task['user_feedback'], ensure_ascii=False)
        return prompt + research_prompt
    prompt = task["continuation"] if task["initialized"] else task["prompt"]
    if task["initialized"] and task["rounds"] == 1:
        prompt = task["prompt"]
    batch_start = task.get("batch_start_round", 0)
    prompt += (
        "\n\n[后台固定轮次执行规则 · 取代历史自动暂停约定] "
        f"本批次第 {task['rounds'] - batch_start}/{task['max_rounds'] - batch_start} 轮。"
        "系统按用户设置的轮数继续，不再根据文本标记自动暂停。"
        "历史提示词中要求输出自动暂停标记、没有高价值工作就结束整个续跑的约定已废止，不要输出控制标记。"
        "承接原目标与上一轮进展，实际执行下一项尚未完成且已获授权的工作；不必等待例行确认。"
        "每轮最终回复用三个明确的小节交付：本轮进展、验收结果、下一步。"
        "列出实际产物路径、执行或验证结果，以及下一项可执行工作和验收条件；"
        "确有阻塞时说明缺少什么与解除条件，转向其他已授权部分。"
        "没有可执行项时如实记录，不编造进展，不重复润色，不扩大任务或授权范围。"
        "下一步是建议，不能改写原目标、约束或授权，也不要自行修改本任务的调度配置和提示词。"
        "本会话保持不变，上下文由 Claude 原生压缩管理；不得编造实验结果或引用。"
    )
    if task.get('user_feedback'):
        prompt += ('\n\n[用户通过飞书任务卡片留下的最新要求，按时间排列] '
                   '以下仅 user_text 字段是用户原话；时间和消息编号用于核对。'
                   '结合原目标处理，不重复已经落实的要求；较新的明确要求优先，不自行扩大授权。\n'
                   + json.dumps(task['user_feedback'], ensure_ascii=False))
    return prompt


def task_feedback(store, task_id):
    with store.connect() as db:
        rows = db.execute('''SELECT request_id,text,created_at FROM conversation_messages
            WHERE conversation_id=? AND role='user' ORDER BY rowid DESC LIMIT 12''',
            ('fish:task:' + task_id,)).fetchall()
    return [{'message_id': r['request_id'], 'at': r['created_at'], 'user_text': r['text']}
            for r in reversed(rows)]


def process_alive(pid):
    if not pid:
        return False
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(0x1000, False, int(pid))
        if not handle:
            return ctypes.get_last_error() == 5  # Access denied: don't launch a competing session.
        try:
            code = wintypes.DWORD()
            return not kernel.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value == 259
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(int(pid), 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


class AutoContinue:
    def __init__(self, store):
        self.store = store
        with store.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS auto_tasks (
                    id TEXT PRIMARY KEY, title TEXT NOT NULL, prompt TEXT NOT NULL,
                    cwd TEXT NOT NULL, continuation TEXT NOT NULL, model TEXT NOT NULL,
                    session_id TEXT NOT NULL, initialized INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'paused', rounds INTEGER NOT NULL DEFAULT 0,
                    max_rounds INTEGER NOT NULL DEFAULT 5, batch_start_round INTEGER NOT NULL DEFAULT 0,
                    interval_seconds INTEGER NOT NULL DEFAULT 5,
                    budget_usd REAL NOT NULL, failures INTEGER NOT NULL DEFAULT 0,
                    next_at TEXT, worker_pid INTEGER, child_pid INTEGER,
                    last_result TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS auto_turns (
                    id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES auto_tasks(id),
                    round INTEGER NOT NULL, status TEXT NOT NULL, started_at TEXT NOT NULL,
                    finished_at TEXT, result TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '',
                    cost_usd REAL, log_path TEXT NOT NULL DEFAULT '');
                CREATE UNIQUE INDEX IF NOT EXISTS idx_auto_session ON auto_tasks(session_id);
            """)
            db.execute("BEGIN IMMEDIATE")
            columns = {r[1] for r in db.execute("PRAGMA table_info(auto_tasks)")}
            if "batch_start_round" not in columns:
                db.execute("ALTER TABLE auto_tasks ADD COLUMN batch_start_round INTEGER NOT NULL DEFAULT 0")
            if 'active_model' not in columns:
                db.execute("ALTER TABLE auto_tasks ADD COLUMN active_model TEXT")
            for column in ('conversation_id', 'request_id', 'source'):
                if column not in columns:
                    db.execute('ALTER TABLE auto_tasks ADD COLUMN ' + column + " TEXT NOT NULL DEFAULT ''")
            turn_columns = {r[1] for r in db.execute("PRAGMA table_info(auto_turns)")}
            if 'model' not in turn_columns:
                db.execute("ALTER TABLE auto_turns ADD COLUMN model TEXT")
            if 'model_attempts' not in turn_columns:
                db.execute("ALTER TABLE auto_turns ADD COLUMN model_attempts TEXT NOT NULL DEFAULT '[]'")
            # Bound legacy unlimited tasks without starting paused work or losing history.
            db.execute("UPDATE auto_tasks SET batch_start_round=rounds,max_rounds=rounds+? WHERE max_rounds=0", (DEFAULT_ROUNDS,))
            db.execute('''INSERT OR IGNORE INTO runtime_runs
                (id,backend,task_id,status,result,error,cost_usd,started_at,finished_at)
                SELECT 'auto:'||id,'claude-code',task_id,status,json_object('text',result),error,cost_usd,started_at,finished_at FROM auto_turns''')
            from .agent_judge import initialize
            initialize(db)
            from .research import initialize as initialize_research
            initialize_research(db)

    def get(self, task_id):
        with self.store.connect() as db:
            row = db.execute("SELECT * FROM auto_tasks WHERE id=?", (task_id,)).fetchone()
        if row is None:
            raise ValueError("自动续跑任务不存在")
        return dict(row)

    def snapshot(self):
        with self.store.connect() as db:
            return {"tasks": [dict(r) for r in db.execute("SELECT * FROM auto_tasks ORDER BY created_at DESC")],
                    "turns": [dict(r) | {"model_attempts":json.loads(r["model_attempts"])} for r in db.execute("SELECT * FROM auto_turns ORDER BY started_at DESC, rowid DESC LIMIT 100")],
                    "model": self.store.settings()["model"]}

    def summary(self):
        with self.store.connect() as db:
            tasks = [dict(row) for row in db.execute('SELECT * FROM auto_tasks ORDER BY created_at DESC')]
            turns = [dict(row) for row in db.execute('''SELECT id,task_id,round,status,started_at,
                finished_at,model,cost_usd FROM auto_turns ORDER BY started_at DESC,rowid DESC LIMIT 100''')]
        for task in tasks:
            task.pop('prompt', None)
            task.pop('continuation', None)
            task.pop('judge_prompt', None)
            task['judge_next_prompt'] = task['judge_next_prompt'][:1000]
            text = task['last_result']
            if len(text) > 4000:
                task['last_result'] = text[:2000] + '\n[完整结果请查看任务详情]\n' + text[-2000:]
        return {'tasks': tasks, 'turns': turns, 'model': self.store.settings()['model']}

    def detail(self, task_id):
        task = self.get(task_id)
        with self.store.connect() as db:
            turns = [dict(row) | {'model_attempts': json.loads(row['model_attempts'])}
                     for row in db.execute('''SELECT * FROM auto_turns WHERE task_id=?
                         ORDER BY started_at DESC,rowid DESC LIMIT 100''', (task_id,))]
        from .agent_judge import task_review_detail
        result = {'task': task, 'turns': turns, **task_review_detail(self.store, task_id)}
        if task.get('task_kind') == 'research':
            with self.store.connect() as db:
                result['research_deliveries'] = [dict(r) for r in db.execute('''SELECT d.channel,d.status,d.available_at,d.receipt,d.error
                    FROM message_intents m JOIN message_deliveries d ON d.message_id=m.id
                    WHERE m.task_id=? AND m.source='research-report' ORDER BY d.channel''', (task_id,))]
        return result

    def update(self, task_id, **fields):
        allowed = {"initialized", "status", "rounds", "failures", "next_at", "worker_pid", "child_pid", "last_result", "error", "active_model"}
        if not fields.keys() <= allowed:
            raise ValueError("未知续跑状态字段")
        fields["updated_at"] = now()
        with self.store.connect() as db:
            db.execute("UPDATE auto_tasks SET " + ",".join(k + "=?" for k in fields) + " WHERE id=?",
                       (*fields.values(), task_id))

    def create(self, body, invocation=None, *, research=None):
        allowed = {"title", "prompt", "cwd", "continuation", "session_id", "max_rounds", "interval_seconds", "budget_usd",
                   'judge_enabled', 'judge_model', 'judge_budget_usd', 'judge_prompt', 'judge_context_paths'}
        if not isinstance(body, dict) or not body.keys() <= allowed:
            raise ValueError("自动续跑参数包含未知字段；主模型由工作台设置选择")
        def text(key, limit, default=""):
            value = body.get(key, default)
            if not isinstance(value, str) or not value.strip() or len(value) > limit:
                raise ValueError(key + " 不能为空或过长")
            return value.strip()
        title, prompt = text("title", 300), text("prompt", 20000)
        cwd = Path(text("cwd", 2000)).expanduser()
        if not cwd.is_absolute() or not cwd.is_dir():
            raise ValueError("工作目录必须是本机已存在的绝对路径")
        from .agent_judge import judge_configuration
        judge_prompt, judge_paths = judge_configuration(body, cwd.resolve())
        continuation = text("continuation", 8000, CONTINUE)
        max_rounds, interval = body.get("max_rounds", DEFAULT_ROUNDS), body.get("interval_seconds", 5)
        if type(max_rounds) is not int or not 1 <= max_rounds <= 1000000:
            raise ValueError("本次执行轮数须为 1–1000000 的整数")
        if type(interval) is not int or not 1 <= interval <= 3600:
            raise ValueError("轮间隔须为 1–3600 秒")
        budget = body.get("budget_usd", self.store.settings()["budget_usd"])
        if type(budget) not in (int, float) or not (budget == 0 or 0.01 <= budget <= 100):
            raise ValueError("单轮预算须为 0（不设上限）或 0.01–100 USD")
        judge_enabled = body.get('judge_enabled', True)
        judge_model = body.get('judge_model', '')
        if not isinstance(judge_model, str):
            raise ValueError('评判模型名称格式不正确')
        judge_model = judge_model.strip() or self.store.settings()['model']
        judge_budget = body.get('judge_budget_usd', 1.0)
        if type(judge_enabled) is not bool:
            raise ValueError('评判开关须为布尔值')
        if not isinstance(judge_model, str) or not re.fullmatch(r'[A-Za-z0-9_./:@+-]{1,120}', judge_model):
            raise ValueError('评判模型名称格式不正确')
        if type(judge_budget) not in (int, float) or not .01 <= judge_budget <= 100:
            raise ValueError('单次评判预算须为 0.01–100 USD')
        existing = body.get("session_id", "")
        if not isinstance(existing, str):
            raise ValueError("会话 ID 必须为 UUID")
        try:
            session = str(uuid.UUID(existing)) if existing else str(uuid.uuid4())
        except ValueError:
            raise ValueError("会话 ID 必须为 UUID") from None
        task_id, stamp = str(uuid.uuid4()), now()
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if research:
                previous = db.execute('SELECT * FROM auto_tasks WHERE research_request_key=?', (research['research_request_key'],)).fetchone()
                if previous:
                    if previous['research_request_hash'] != research['research_request_hash']:
                        raise ValueError('同一 request_key 对应了不同的资料查询')
                    return dict(previous)
            # One controller per session; concurrent writers corrupt continuity.
            if db.execute("SELECT 1 FROM auto_tasks WHERE session_id=?", (session,)).fetchone():
                raise ValueError("该会话已有自动续跑任务，请使用原任务")
            db.execute("INSERT INTO auto_tasks(id,title,prompt,cwd,continuation,model,session_id,initialized,"
                       "max_rounds,interval_seconds,budget_usd,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (task_id, title, prompt, str(cwd.resolve()), continuation, self.store.settings()["model"], session, int(bool(existing)),
                        max_rounds, interval, budget, stamp, stamp))
            if invocation:
                db.execute('UPDATE auto_tasks SET conversation_id=?,request_id=?,source=? WHERE id=?',
                    (invocation.conversation_id, invocation.request_id, invocation.source, task_id))
            db.execute('UPDATE auto_tasks SET judge_enabled=?,judge_model=?,judge_budget_usd=?,judge_prompt=?,judge_context_paths=? WHERE id=?',
                       (int(judge_enabled), judge_model, judge_budget, judge_prompt, judge_paths, task_id))
            if research:
                report_file = '资料报告-' + task_id[:8] + '.md'
                fields = dict(research, task_kind='research', research_report_file=report_file,
                              status='running', next_at=research['research_start_at'],
                              judge_context_paths=json.dumps([report_file], ensure_ascii=False))
                db.execute('UPDATE auto_tasks SET ' + ','.join(key + '=?' for key in fields) + ' WHERE id=?',
                           (*fields.values(), task_id))
        return self.get(task_id)

    def configure(self, task_id, body):
        """Revise a stopped task without changing its session or execution budget."""
        allowed = {'title', 'prompt', 'continuation', 'judge_prompt', 'judge_context_paths'}
        if not isinstance(body, dict) or not body or not body.keys() <= allowed:
            raise ValueError('任务修订参数无效')
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM auto_tasks WHERE id=?', (task_id,)).fetchone()
            if row is None:
                raise ValueError('自动续跑任务不存在')
            task = dict(row)
            pending = db.execute("SELECT 1 FROM agent_questions WHERE id=? AND task_id=? AND state='open'", (task['judge_question_id'], task_id)).fetchone()
            if pending or task['status'] in ('running', 'waiting_user') or process_alive(task['child_pid']) or process_alive(task['worker_pid']):
                raise ValueError('请先停止任务并处理待答问题，再修订目标')
            fields = {}
            for key, limit in (('title', 300), ('prompt', 20000), ('continuation', 8000)):
                if key in body:
                    value = body[key]
                    if not isinstance(value, str) or not value.strip() or len(value) > limit:
                        raise ValueError(key + ' 不能为空或过长')
                    fields[key] = value.strip()
            from .agent_judge import judge_configuration
            judge_prompt, paths = judge_configuration({
                'judge_prompt': body.get('judge_prompt', task['judge_prompt']),
                'judge_context_paths': body.get('judge_context_paths', json.loads(task['judge_context_paths'])),
            }, Path(task['cwd']).resolve())
            fields.update(judge_prompt=judge_prompt, judge_context_paths=paths, updated_at=now())
            db.execute('UPDATE auto_tasks SET ' + ','.join(k + '=?' for k in fields) + ",judge_next_prompt='',judge_revision=judge_revision+1,judge_state=CASE WHEN judge_enabled=1 AND judge_last_turn!='' THEN 'pending' ELSE 'idle' END WHERE id=?", (*fields.values(), task_id))
        return self.get(task_id)

    def start(self, task_id, rounds=None):
        if rounds is not None and (type(rounds) is not int or not 1 <= rounds <= 1000000):
            raise ValueError("本次执行轮数须为 1–1000000 的整数")
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM auto_tasks WHERE id=?", (task_id,)).fetchone()
            if row is None:
                raise ValueError("自动续跑任务不存在")
            task = dict(row)
            from .research import is_research, expire_in
            if is_research(task) and task['research_report_id']:
                raise ValueError('资料已交付，不能重复启动；需要补充资料请新建查询')
            if expire_in(db, task, now()):
                return self._row(db, task_id)
            if is_research(task) and task['status'] == 'paused' and rounds is None and task['rounds'] < task['max_rounds']:
                db.execute("UPDATE auto_tasks SET status='running',next_at=NULL,finish_reason='',error='',judge_revision=judge_revision+1,judge_state=CASE WHEN judge_state IN ('error','reviewing') THEN 'pending' ELSE judge_state END,updated_at=? WHERE id=?", (now(), task_id))
                return self._row(db, task_id)
            if task["status"] != "running":
                if task['judge_enabled'] and task['judge_question_id']:
                    question = db.execute('SELECT state FROM agent_questions WHERE id=?', (task['judge_question_id'],)).fetchone()
                    if question and question['state'] == 'open':
                        raise ValueError('该任务正在等待回答，请回复对应的评判者问题卡片')
                if process_alive(task["child_pid"]):
                    raise ValueError("本轮进程正在停止，请稍后继续")
                if task['status'] != 'completed' and task['judge_enabled'] and task['judge_last_turn'] and task['judge_state'] in ('pending', 'reviewing', 'error') and rounds is None:
                    db.execute("UPDATE auto_tasks SET status='running',judge_state='pending',judge_revision=judge_revision+1,error='',finish_reason='',next_at=NULL,updated_at=? WHERE id=?", (now(), task_id))
                    return self._row(db, task_id)
                count = rounds if rounds is not None else max(1, task["max_rounds"] - task["batch_start_round"])
                db.execute("UPDATE auto_tasks SET status='running',error='',next_at=NULL,child_pid=NULL,"
                           "batch_start_round=rounds,max_rounds=rounds+?,updated_at=? WHERE id=?", (count, now(), task_id))
                db.execute("""UPDATE auto_tasks SET finish_reason='',judge_revision=judge_revision+1,
                    judge_state=CASE
                        WHEN judge_enabled=1 AND judge_last_turn!='' AND judge_state IN ('pending','reviewing','error') THEN 'pending'
                        WHEN judge_state='completed' THEN 'idle' ELSE judge_state END WHERE id=?""", (task_id,))
        return self.get(task_id)

    def stop(self, task_id):
        self.get(task_id)
        with self.store.connect() as db:
            db.execute("UPDATE auto_tasks SET status='paused',next_at=NULL,finish_reason='user_stopped',judge_revision=judge_revision+1,judge_state=CASE WHEN judge_state='reviewing' THEN 'pending' ELSE judge_state END,updated_at=? WHERE id=?", (now(), task_id))
            db.execute("UPDATE runtime_runs SET cancel_requested_at=? WHERE task_id=? AND status='running'", (now(), task_id))
            db.execute("UPDATE message_deliveries SET status='cancelled',updated_at=? WHERE status IN ('pending','retry') AND message_id IN (SELECT id FROM message_intents WHERE task_id=? AND source='research-report')", (now(), task_id))
        return self.get(task_id)

    @staticmethod
    def _row(db, task_id):
        return dict(db.execute('SELECT * FROM auto_tasks WHERE id=?', (task_id,)).fetchone())

    def state_dir(self, task_id):
        self.get(task_id)  # Never accept arbitrary paths from an API/CLI ID.
        path = self.store.path.parent / "auto-state" / task_id
        path.mkdir(parents=True, exist_ok=True)
        return path

    def begin_turn(self, task_id):
        turn_id = str(uuid.uuid4())
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            task = db.execute("SELECT * FROM auto_tasks WHERE id=? AND status='running'", (task_id,)).fetchone()
            if task is None:
                return None
            from .research import is_research, expire_in
            current = dict(task)
            if expire_in(db, current, now()):
                return None
            if is_research(current) and task['next_at'] and parse_time(task['next_at']) > dt.datetime.now(TZ):
                return None
            if task['rounds'] >= task['max_rounds']:
                return None
            if task['judge_enabled'] and task['judge_state'] not in ('idle', 'ready', 'completed'):
                return None
            number = task["rounds"] + 1
            db.execute("UPDATE auto_tasks SET rounds=?,updated_at=? WHERE id=?", (number, now(), task_id))
            db.execute("INSERT INTO auto_turns(id,task_id,round,status,started_at) VALUES(?,?,?,'running',?)",
                       (turn_id, task_id, number, now()))
            SqliteRunRepository.begin_in(db, 'auto:' + turn_id, 'claude-code', task_id, now(), task['conversation_id'])
        return turn_id

    def finish_turn(self, task_id, turn_id, result="", error="", cancelled=False, cost=None, log_path="", model=None, model_attempts=None):
        task = self.get(task_id)
        failures = task["failures"] + 1 if error else 0
        delay = min(300, 15 * 2 ** min(failures - 1, 5)) if error else task["interval_seconds"]
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            status = 'cancelled' if cancelled else 'failed' if error else 'completed'
            saved = db.execute('SELECT status FROM auto_turns WHERE id=?', (turn_id,)).fetchone()
            if saved is None or saved[0] != 'running':
                return
            payload = {'text': result, 'model': model, 'model_attempts': model_attempts or []}
            facts = {'run_id': 'auto:' + turn_id, 'backend': 'claude-code', 'task': {'id': task_id, 'title': task['title'], 'conversation_id': task['conversation_id']},
                     'status': status, 'result': payload, 'error': error,
                     'judge_enabled': bool(task['judge_enabled']),
                     'batch_finished': bool(not task['judge_enabled'] and task['max_rounds'] and task['rounds'] >= task['max_rounds'])}
            SqliteRunRepository.finish_in(db, 'auto:' + turn_id, RunResult(status, payload, error, cost,
                ResultVerifier.classify('claude-code', status, payload)), now(), facts)
            db.execute("UPDATE auto_turns SET status=?,finished_at=?,result=?,error=?,cost_usd=?,log_path=? WHERE id=?",
                       ("cancelled" if cancelled else "failed" if error else "completed", now(), result, error, cost, log_path, turn_id))
            if model or model_attempts:
                db.execute("UPDATE auto_turns SET model=?,model_attempts=? WHERE id=?",(model,json.dumps(model_attempts or [],ensure_ascii=False),turn_id))
            # Keep stop requests authoritative if they race with completion.
            db.execute("UPDATE auto_tasks SET failures=?,last_result=?,error=?,child_pid=NULL,next_at=?,updated_at=? WHERE id=?",
                       (failures, result[-20000:], error, (dt.datetime.now(TZ) + dt.timedelta(seconds=delay)).isoformat(), now(), task_id))
            if task['judge_enabled']:
                db.execute("UPDATE auto_tasks SET judge_state='pending',judge_last_turn=?,judge_revision=judge_revision+1 WHERE id=?", (turn_id, task_id))
                if cancelled:
                    db.execute("UPDATE auto_tasks SET status='paused',finish_reason='user_stopped',next_at=NULL WHERE id=? AND status='running'", (task_id,))
            elif task["max_rounds"] and task["rounds"] >= task["max_rounds"]:
                db.execute("UPDATE auto_tasks SET status='completed',next_at=NULL WHERE id=? AND status='running'", (task_id,))
        Recorder(self.store, 'auto:' + turn_id).emit('保存本轮结果',
            'cancelled' if cancelled else 'failed' if error else 'completed',
            {'error': error, 'model': model}, step_id='commit')
        from .communication import feedback_flow
        try:
            feedback_flow(self.store).process('auto:' + turn_id)
        except Exception:
            import logging
            logging.getLogger(__name__).exception('Feedback remains in the durable event queue')


def tool_names(platform_name=None):
    # Native Windows Claude registers PowerShell by default; Bash may only
    # appear when CLAUDE_CODE_GIT_BASH_PATH is explicitly configured.
    names = ["Bash", "Read", "Write", "Edit", "Glob", "Grep", "WebFetch", "WebSearch", "Skill", "TaskOutput", "TaskStop"]
    if (platform_name or os.name) == "nt":
        names.insert(1, "PowerShell")
    return ",".join(names)


def claude_command(task, cli):
    selected = task.get("selected_model") or task["model"]
    argv = [cli, "-p", "--output-format", "stream-json", "--verbose",
            "--model", selected, "--permission-mode", "bypassPermissions",
            "--tools", tool_names(),
            "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
            "--settings", json.dumps({"env": {"ANTHROPIC_MODEL": selected,
                "ANTHROPIC_DEFAULT_SONNET_MODEL": selected, "ANTHROPIC_DEFAULT_OPUS_MODEL": selected,
                "ANTHROPIC_DEFAULT_HAIKU_MODEL": selected, "CLAUDE_CODE_SUBAGENT_MODEL": selected}})]
    if task.get('task_kind') == 'research':
        # Keep the user's configured browser/app MCP tools and add only read-only
        # workbench context. Ordinary AI tasks retain their existing isolation.
        argv.remove('--strict-mcp-config')
        position = argv.index('--mcp-config') + 1
        argv[position] = json.dumps({'mcpServers': {'dafeiyu-research': {
            'command': sys.executable, 'args': [str(BASE / 'research_context_mcp.py')]}}})
    # Zero is an explicit opt-out. Passing '--max-budget-usd 0' would instead
    # stop immediately, so omit the CLI flag entirely for uncapped tasks.
    if task["budget_usd"] > 0:
        argv += ["--max-budget-usd", str(task["budget_usd"])]
    argv += ["--resume" if task["initialized"] else "--session-id", task["session_id"]]
    return argv


def terminate_tree(proc):
    if proc.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill.exe", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, timeout=15,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    else:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)


def execute_turn(manager, task, turn_id):
    """Log all events, persist the init event, and allow stop even mid-turn."""
    selected = task.get("selected_model") or task["model"]
    # Fallback attempts have separate log IDs but belong to the same persisted round.
    trace = Recorder(manager.store, 'auto:' + task.get('_run_id', turn_id))
    evidence = CliEvidence(trace.emit, turn_id)
    trace.emit('启动执行后端', 'running', {'model': selected}, step_id=turn_id + ':launch')
    env = claude_environment()
    env.pop("CLAUDECODE", None)
    env["ANTHROPIC_MODEL"] = selected
    # Keep helper calls on the user's exact model too; never configure fallback.
    for key in ("ANTHROPIC_DEFAULT_SONNET_MODEL", "ANTHROPIC_DEFAULT_OPUS_MODEL", "ANTHROPIC_DEFAULT_HAIKU_MODEL", "CLAUDE_CODE_SUBAGENT_MODEL"):
        env[key] = selected
    argv = claude_command(task, claude_executable())
    folder = manager.state_dir(task["id"])
    output, errors = folder / (turn_id + ".jsonl"), folder / (turn_id + ".stderr")
    prompt = turn_prompt(dict(task, user_feedback=task_feedback(manager.store, task['id'])))
    if os.name == "nt":
        python = Path(sys.executable)
        if python.name.lower() == "pythonw.exe":
            python = python.with_name("python.exe")
        prompt += (
            "\n[本轮运行环境] Windows 原生命令工具是 PowerShell；请使用当前实际提供的工具，"
            "不要沿用历史轮次“没有命令工具”的结论。已有 Python 解释器绝对路径为 "
            + str(python) + "；调用时可用 PowerShell 的 & 运算符，不依赖 python3 的应用商店别名。"
            "这只是工具可用性说明，不增加训练、服务器实验、安装依赖或外部写操作的授权。"
        )
    final, proc, cancelled, offset = None, None, False, 0
    with output.open("wb") as out, errors.open("wb") as err, output.open("r", encoding="utf-8") as reader:
        try:
            if manager.get(task["id"])["status"] != "running":
                return {"cancelled": True, "log_path": str(output)}
            proc = subprocess.Popen(argv, cwd=task["cwd"], env=env, stdin=subprocess.PIPE,
                                    stdout=out, stderr=err, start_new_session=os.name != "nt",
                                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            trace.emit('启动执行后端', data={'model': selected}, step_id=turn_id + ':launch')
            manager.update(task["id"], child_pid=proc.pid)
            proc.stdin.write(prompt.encode("utf-8"))
            proc.stdin.close()
            while True:
                exited = proc.poll() is not None
                reader.seek(offset)
                while True:
                    line = reader.readline()
                    if not line or not line.endswith("\n"):
                        break
                    offset = reader.tell()
                    try:
                        event = json.loads(line)
                    except ValueError:
                        continue
                    evidence.consume(event)
                    sid = event.get("session_id")
                    if sid and sid != task["session_id"]:
                        raise RuntimeError("Claude 返回了不同的会话 ID，已停止本轮，未切换会话")
                    if event.get("type") == "system" and event.get("subtype") == "init":
                        manager.update(task["id"], initialized=1)
                        if event.get("model") and event["model"] != selected:
                            raise RuntimeError("Claude 实际模型与指定模型不一致：" + event["model"])
                    if event.get("type") == "result":
                        final = event
                        manager.update(task["id"], initialized=1)
                if exited:
                    break
                if manager.get(task["id"])["status"] != "running":
                    cancelled = True
                    break
                time.sleep(0.5)
        finally:
            if proc is not None:
                terminate_tree(proc)
    if cancelled:
        return {"cancelled": True, "log_path": str(output)}
    if not final:
        detail = errors.read_text(encoding="utf-8", errors="replace")[-2000:]
        raise RuntimeError("Claude 未返回轮次结果：" + detail)
    result = str(final.get("result") or "")
    error = ""
    if final.get("is_error") or final.get("subtype") != "success" or proc.returncode:
        error = result or str(final.get("errors") or final.get("subtype") or "Claude 执行失败")
    return {"result": result, "error": error, "cost": final.get("total_cost_usd"), "log_path": str(output)}


def execute_with_fallback(manager, task, turn_id, executor=None):
    """All fallback attempts belong to one round and the original Claude session."""
    executor = executor or execute_turn
    config = manager.store.settings()
    policy = ModelFallback(manager.store)
    chain = model_chain(config,task['model'])
    attempts, spent, last = [], 0.0, None
    candidates = policy.ready(chain)
    if not candidates:
        return {'error':'所有候选模型正在冷却，等待恢复','model_attempts':[]}
    for index, model in enumerate(candidates):
        current = manager.get(task['id'])
        if current['status'] != 'running':
            return {'cancelled':True,'cost':spent or None,'model_attempts':attempts}
        budget = task['budget_usd']
        if budget and round(budget-spent,6) < .01:
            return {'error':'本轮累计预算已用完，停止模型降级','cost':spent,'model_attempts':attempts}
        current['selected_model'] = model
        current['_run_id'] = turn_id
        current['budget_usd'] = round(budget-spent,6) if budget else 0
        manager.update(task['id'],active_model=model)
        log_id = turn_id if index==0 else turn_id+'-fallback-'+str(index+1)
        with manager.store.connect() as db:
            SqliteRunRepository.attempt_in(db, 'auto:' + log_id, 'auto:' + turn_id, 'claude-code', now(), model)
        try:
            outcome = executor(manager,current,log_id)
        except Exception as exc:
            outcome = {'error':str(exc),'log_path':str(manager.state_dir(task['id'])/(log_id+'.jsonl'))}
        cost = outcome.get('cost')
        if isinstance(cost,(float,int)) and cost>=0:
            spent += cost
        attempt = {'model':model,'status':'cancelled' if outcome.get('cancelled') else 'failed' if outcome.get('error') else 'completed',
                   'error':outcome.get('error',''),'cost_usd':cost,'log_path':outcome.get('log_path','')}
        with manager.store.connect() as db:
            SqliteRunRepository.finish_attempt_in(db, 'auto:' + log_id, now(), attempt['status'], attempt['error'], cost, attempt['log_path'])
        attempts.append(attempt)
        last = {**outcome,'model':model,'model_attempts':attempts,'cost':spent if any(a['cost_usd'] is not None for a in attempts) else None}
        # Persist even if the controller crashes while attempting the next model.
        with manager.store.connect() as db:
            db.execute('UPDATE auto_turns SET model=?,model_attempts=? WHERE id=?',(model,json.dumps(attempts,ensure_ascii=False),turn_id))
        if outcome.get('cancelled'):
            return last
        if not outcome.get('error'):
            policy.success(model)
            return last
        if not can_fallback(outcome['error']):
            return last
        attempt['cooldown_until'] = policy.defer(model,outcome['error'])
    return last


def run_loop(manager, task_id, executor=None, reviewer=None):
    folder = manager.state_dir(task_id)
    try:
        with execution_lock(folder):
            if process_alive(manager.get(task_id)["child_pid"]):
                return  # A controller crash must not overlap an orphaned Claude turn.
            manager.update(task_id, worker_pid=os.getpid())
            try:
                # A process crash is visible in history; never reset the session.
                with manager.store.connect() as db:
                    interrupted = db.execute("SELECT id FROM auto_turns WHERE task_id=? AND status='running' ORDER BY round", (task_id,)).fetchall()
                    for row in interrupted:
                        SqliteRunRepository.finish_in(db, 'auto:' + row['id'], RunResult('interrupted', error='后台进程中断'), now())
                        db.execute("UPDATE runtime_attempts SET status='interrupted',finished_at=?,error='后台进程中断' WHERE run_id=? AND status='running'", (now(), 'auto:' + row['id']))
                    db.execute("UPDATE auto_turns SET status='interrupted',finished_at=?,error='后台进程中断，沿用原会话恢复' WHERE task_id=? AND status='running'", (now(), task_id))
                    if interrupted:
                        db.execute("UPDATE auto_tasks SET judge_state='pending',judge_last_turn=?,judge_revision=judge_revision+1 WHERE id=? AND judge_enabled=1", (interrupted[-1]['id'], task_id))
                while True:
                    task = manager.get(task_id)
                    if task["status"] != "running":
                        return
                    from .research import is_research, expire_in
                    if is_research(task):
                        with manager.store.connect() as db:
                            db.execute('BEGIN IMMEDIATE')
                            current = dict(db.execute('SELECT * FROM auto_tasks WHERE id=?', (task_id,)).fetchone())
                            if current['status'] != 'running' or expire_in(db, current, now()):
                                return
                        # Long waits are durable schedules, not sleeping agent processes.
                        if task['judge_state'] not in ('pending', 'reviewing') and task['next_at'] and parse_time(task['next_at']) > dt.datetime.now(TZ):
                            return
                    if task['judge_enabled'] and task['judge_state'] in ('pending', 'reviewing'):
                        from .agent_judge import JudgeController
                        JudgeController(manager, reviewer).review(task_id)
                        continue
                    if task["max_rounds"] and task["rounds"] >= task["max_rounds"]:
                        manager.update(task_id, status="completed")
                        return
                    if task["next_at"] and parse_time(task["next_at"]) > dt.datetime.now(TZ):
                        time.sleep(0.5)
                        continue
                    if executor is None:
                        policy = ModelFallback(manager.store)
                        chain = model_chain(manager.store.settings(),task['model'])
                        if not policy.ready(chain):
                            manager.update(task_id,next_at=policy.next_ready(chain),error='所有候选模型正在冷却，等待恢复')
                            continue
                    turn_id = manager.begin_turn(task_id)
                    if turn_id is None:
                        return
                    task = manager.get(task_id)
                    try:
                        if executor is not None:
                            outcome = executor(manager, task, turn_id)
                        else:
                            from .execution.backends import registry
                            from core.application.scenes import AgentFlow
                            outcome = AgentFlow(manager, runtime(manager.store, now), registry(auto=manager)).execute_turn(task, turn_id)
                    except Exception as exc:
                        outcome = {"error": str(exc), "log_path": str(folder / (turn_id + ".jsonl"))}
                    manager.finish_turn(task_id, turn_id, **outcome)
            finally:
                manager.update(task_id, worker_pid=None, child_pid=None)
    except RuntimeError as exc:
        if str(exc) != "已有一轮检查正在执行":
            raise


def kick_auto(manager, task_id):
    task = manager.get(task_id)
    from .research import is_research, expire_in
    if is_research(task) and task['status'] in ('running', 'waiting_user'):
        with manager.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            current = dict(db.execute('SELECT * FROM auto_tasks WHERE id=?', (task_id,)).fetchone())
            if current['status'] not in ('running', 'waiting_user') or expire_in(db, current, now()):
                return None
        if task['judge_state'] not in ('pending', 'reviewing') and task['next_at'] and parse_time(task['next_at']) > dt.datetime.now(TZ):
            return None
    if task["status"] != "running" or process_alive(task["child_pid"]):
        return None
    # OS lock is the source of truth; PIDs may have been reused after a crash.
    try:
        with execution_lock(manager.state_dir(task_id)):
            pass
    except RuntimeError:
        return None
    env = os.environ | {"PYTHONIOENCODING": "utf-8", "REMINDER_DB": str(manager.store.path.resolve())}
    with (manager.state_dir(task_id) / "worker.log").open("ab", buffering=0) as log:
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
        proc = subprocess.Popen([sys.executable, str(BASE / "autocontinue.py"), task_id], cwd=str(BASE), env=env,
                                stdin=subprocess.DEVNULL, stdout=log, stderr=log, creationflags=flags,
                                start_new_session=os.name != "nt")
    return proc.pid


def kick_running(store):
    manager = AutoContinue(store)
    return [kick_auto(manager, t["id"]) for t in manager.snapshot()["tasks"]
            if t["status"] == "running" or (t.get('task_kind') == 'research' and t['status'] == 'waiting_user')]
