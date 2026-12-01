"""Compose execution feedback. Execution lifecycle owns facts, this module owns wording."""
from core.infrastructure.messaging_repository import communications, SqliteMessages
from .fish_link import fish_notification
from .settings import now
from core.application.feedback import FeedbackFlow
from core.communication import CommunicationPolicy
from core.contracts import MessageIntent
from .contracts import ExecutionResult
import uuid


def execution_feedback(task, result):
    if not task['notify']:
        return None
    if task['action'] == 'mcd':
        return fish_notification(result.payload.get('message'), reminder=False) if result.ok and result.payload.get('hit') else None
    if task['action'] == 'notify' and result.ok:
        return fish_notification(result.payload['text'])
    labels = {'found': '查到相关信息', 'not_found': '所查来源未发现相关信息',
              'uncertain': '暂不能确认', 'failed': '查询未成功', 'expired': '错过执行窗口'}
    label = labels.get(result.payload.get('status'), '查询完成' if result.ok else '执行失败')
    text = f"【{task['title']}】\n{label}\n{result.payload.get('summary') or '执行过程未成功完成，详情已保存在管理页。'}"
    text += '\n查询时间：' + (result.payload.get('checked_at') or now())
    sources = result.payload.get('sources') or []
    if sources:
        text += '\n来源：\n' + '\n'.join(s['url'] for s in sources if s.get('url'))
    # "小鱼来提醒你啦" belongs to reminders. Query results speak for themselves.
    return fish_notification(text, reminder=task['action'] == 'notify')


def compose_result(facts):
    status = facts['status']
    if status in ('cancelled', 'retry', 'interrupted'):
        return None
    task, result = facts['task'], facts['result']
    auto = facts.get('backend') == 'claude-code'
    if auto and not facts.get('batch_finished'):
        return None
    if auto:
        text = '这一批推进结束啦～「' + task['title'] + '」的进展已保存。' + (' 最近一轮未成功：' + facts.get('error', '')[:250] if status != 'completed' else '')
        kind, channels = 'feedback', ('web', 'desktop', 'feishu')
    else:
        kind = 'reminder' if task['action'] == 'notify' else 'feedback'
        channels = CommunicationPolicy().channels(kind, task['notify'])
        if task['action'] == 'mcd' and (status != 'completed' or not result.get('hit')):
            channels = ('web',)
        if task['action'] == 'scan':
            channels = ('web', 'desktop', 'feishu')
        text = execution_feedback(task, ExecutionResult(status == 'completed', result, facts.get('error', '')))
        if not text:
            text = result.get('summary') or ('检查结束：' if task['action'] == 'scan' else '执行结果：') + task['title']
            if facts.get('error'):
                text += '。' + facts['error'][:250]
    return MessageIntent(key='result:' + (task['id'] if not auto else facts['run_id']), kind=kind,
        title=task['title'], text=text, channels=channels, source='execution-result',
        task_id=task['id'], run_id=facts['run_id'], conversation_id=task.get('conversation_id', ''),
        url='http://127.0.0.1:8765/?view=activity&execution=' + facts['run_id'],
        priority=0 if kind == 'reminder' else 10, expires_at=task.get('expires_at'))


def project_notification(db, facts, message_id):
    task = facts['task']
    if facts.get('backend') == 'claude-code' or not task.get('notify'):
        return
    if task['action'] == 'mcd' and (facts['status'] != 'completed' or not facts['result'].get('hit')):
        return
    key = str(uuid.uuid5(uuid.NAMESPACE_URL, 'task-result:' + task['id']))
    identifier = str(uuid.uuid5(uuid.NAMESPACE_URL, 'notification:' + message_id))
    message = db.execute('SELECT text,created_at FROM message_intents WHERE id=?', (message_id,)).fetchone()
    # Consumer and projection share a transaction; a crash never creates two sending paths.
    owner = db.execute('SELECT status FROM work_tasks WHERE id=?', (task['id'],)).fetchone()
    if not owner or owner[0] == 'cancelled':
        db.execute("UPDATE message_deliveries SET status='cancelled' WHERE message_id=? AND status='pending'", (message_id,))
        return
    db.execute('''INSERT OR IGNORE INTO work_notifications
        (id,task_id,run_id,dedup_key,text,available_at,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)''',
        (identifier, task['id'], facts['run_id'].split(':', 1)[1], key, message['text'], message['created_at'], message['created_at'], message['created_at']))
    actual = db.execute('SELECT id FROM work_notifications WHERE dedup_key=?', (key,)).fetchone()[0]
    db.execute("UPDATE message_deliveries SET legacy_id=? WHERE message_id=? AND channel='feishu'", (actual, message_id))


def feedback_flow(store, clock=now):
    return FeedbackFlow(communications(store, clock), compose_result, project_notification)


def migrate_notifications(store, clock=now):
    """Import old channel records once; sent/unknown records are never queued anew."""
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        for found in db.execute('''SELECT n.* FROM work_notifications n LEFT JOIN message_deliveries d ON d.legacy_id=n.id
            WHERE d.id IS NULL OR (n.status='cancelled' AND d.status IN ('pending','retry'))
            OR (n.status='sending' AND d.status IN ('pending','retry')) OR (d.attempts=0 AND n.recipient IS NOT NULL)''').fetchall():
            row = dict(found)
            linked = db.execute('SELECT * FROM message_deliveries WHERE legacy_id=?', (row['id'],)).fetchone()
            if linked:
                if row['status'] == 'cancelled' and linked['status'] in ('pending', 'retry'):
                    db.execute("UPDATE message_deliveries SET status='cancelled' WHERE id=?", (linked['id'],))
                # The legacy binding is an authoritative migration input until the first claim.
                if linked['attempts'] == 0 and row['recipient']:
                    db.execute('UPDATE message_deliveries SET target=? WHERE id=?', (row['recipient'], linked['id']))
                if row['status'] == 'sending' and linked['status'] in ('pending', 'retry'):
                    db.execute("UPDATE message_deliveries SET status='sending',attempts=?,lease_until=? WHERE id=?", (row['attempts'], row['lease_until'], linked['id']))
                continue
            intent = MessageIntent(key='legacy-notification:' + row['id'], kind='reminder', title='历史任务通知',
                text=row['text'], channels=('feishu', 'web'), source='legacy-notification',
                run_id='work:' + row['run_id'] if row['run_id'] else '', task_id=row['task_id'])
            message_id = SqliteMessages.publish_in(db, intent, row['created_at'], row['id'])
            db.execute('''UPDATE message_deliveries SET status=?,attempts=?,target=?,receipt=?,error=?,
                available_at=?,lease_until=?,updated_at=? WHERE message_id=? AND channel='feishu' ''',
                (row['status'], row['attempts'], row['recipient'], row['message_id'], row['error'], row['available_at'], row['lease_until'], row['updated_at'], message_id))
