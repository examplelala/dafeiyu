"""Notification outbox dispatcher; delivery goes through the shared channel."""
from core.infrastructure.messaging_repository import communications
import datetime as dt
import json
from pathlib import Path

from core.channels import SendError, feishu as feishu_channel
from .contracts import Notification, Receipt
from .settings import TZ, BASE

__all__ = ["NotificationDispatcher", "FeishuSelfSender", "SendError", "notify_channel"]


def notify_channel(store_path):
    """Per-deployment switch kept next to the database so tests stay isolated.

    ``off`` disables the outbox. ``feishu`` and ``fish`` both deliver through
    the single bound fish chat; the difference is historical.
    """
    try:
        value = json.loads((Path(store_path).parent / "notify-channel.json").read_text("utf-8-sig"))
        return value.get("channel", "feishu")
    except Exception:
        return "feishu"


class FeishuSelfSender:
    """Deliver to the bound 1:1 chat of the fish bot."""

    def __init__(self, channel=None):
        self.channel = channel or feishu_channel

    def resolve_self(self):
        config = self.channel.load_config()
        if not config.get("enabled") or not config.get("chat_id"):
            raise SendError("飞书小鱼入口未启用，未发送通知")
        return config["chat_id"]

    def send(self, notification):
        if not notification.recipient:
            raise SendError("没有固定的收件会话，未发送")
        config = self.channel.load_config()
        if config.get("chat_id") != notification.recipient:
            raise SendError("收件会话发生变化，未向其他会话发送", uncertain=True)
        # Validate and send with one snapshot; send_text must not reload a new target.
        receipt = self.channel.send_card(notification.text, notification.idempotency_key,
                                         metadata=notification.metadata, config=config)
        return Receipt(receipt.message_id, notification.recipient)


class NotificationDispatcher:
    """Compatibility facade over the shared, channel-specific delivery owner."""
    def __init__(self, repository, sender=None, clock=None, quiet=None):
        self.repository = repository
        self.sender = sender or FeishuSelfSender()
        self.clock = clock or (lambda: dt.datetime.now(TZ))
        self.quiet = quiet or self.quiet_now

    def quiet_now(self):
        path = (feishu_channel.config_path().with_name('preferences.json') if self.repository.store.path.parent.resolve() == BASE.resolve()
                else self.repository.store.path.parent / 'preferences.json')
        try:
            value = json.loads(path.read_text('utf-8-sig')).get('muted_until', '')
            return bool(value and value > self.clock().isoformat(timespec='seconds'))
        except (OSError, ValueError, TypeError):
            return False

    def flush(self, limit=10):
        from core.communication import DeliveryService
        from core.contracts import DeliveryReceipt
        from .communication import feedback_flow, migrate_notifications
        stamp = lambda: self.clock().isoformat(timespec='seconds')
        feedback_flow(self.repository.store, stamp).process()
        migrate_notifications(self.repository.store, stamp)
        communication = communications(self.repository.store, stamp)
        def send(row):
            if notify_channel(self.repository.store.path) == 'off':
                return DeliveryReceipt('feishu', status='cancelled')
            recipient = self.sender.resolve_self()
            if row['target'] and row['target'] != recipient:
                raise SendError('收件会话发生变化，未向其他会话发送', uncertain=True)
            key = row['message_id']
            with self.repository.store.connect() as db:
                db.execute('UPDATE message_deliveries SET target=? WHERE id=? AND target IS NULL', (recipient, row['id']))
                db.execute('UPDATE delivery_attempts SET target=? WHERE delivery_id=? AND number=?', (recipient, row['id'], row['attempts']))
                if row['legacy_id']:
                    legacy = db.execute('SELECT dedup_key,recipient FROM work_notifications WHERE id=?', (row['legacy_id'],)).fetchone()
                    if legacy and legacy['recipient'] and legacy['recipient'] != recipient:
                        raise SendError('收件会话发生变化，未向其他会话发送', uncertain=True)
                    if legacy:
                        key = legacy['dedup_key']
                    db.execute('UPDATE work_notifications SET recipient=? WHERE id=? AND recipient IS NULL', (recipient, row['legacy_id']))
            metadata = {k: row.get(k, '') for k in ('kind', 'title', 'task_id', 'run_id', 'source', 'url')}
            try:
                extra = json.loads(row.get('metadata') or '{}')
            except (ValueError, TypeError):
                extra = {}
            metadata.update(extra)
            metadata['created_at'] = row.get('message_created_at', '')
            if row['kind'] == 'direct':
                metadata.setdefault('card_type', 'feedback')  # An explicit outgoing note is not native daily chat.
            if row['run_id'].startswith('auto:'):
                metadata['card_type'] = 'task'
            elif row['run_id'].startswith('work:') and row['kind'] != 'reminder':
                with self.repository.store.connect() as db:
                    task = db.execute('SELECT action FROM work_tasks WHERE id=?', (row['task_id'],)).fetchone()
                if task and task['action'] == 'query':
                    metadata['card_type'] = 'query'
            if row['run_id']:
                with self.repository.store.connect() as db:
                    run = db.execute('SELECT status,result,error FROM runtime_runs WHERE id=?', (row['run_id'],)).fetchone()
                if run:
                    metadata['status'] = run['status']
                    try:
                        result = json.loads(run['result'] or '{}')
                    except (ValueError, TypeError):
                        result = {}
                    if not isinstance(result, dict):
                        result = {}
                    # Query payloads distinguish found/not_found/uncertain; the
                    # runtime status alone would render "uncertain" as success.
                    if result.get('status') in ('found', 'not_found', 'uncertain', 'failed', 'expired'):
                        metadata['outcome'] = result['status']
                    if row['run_id'].startswith('auto:'):
                        detail = result.get('text', '')
                        if isinstance(detail, str) and detail.strip():
                            metadata['details'] = [{'title': '本轮交付与验收记录', 'text': detail}]
                    if run['error']:
                        metadata.setdefault('details', []).append({'title': '异常详情', 'text': run['error']})
            source = row.get('source') or ''
            if source.startswith('agent-judge-question:'):
                question_id = source.split(':', 1)[1]
                with self.repository.store.connect() as db:
                    question = db.execute('SELECT q.*,r.summary FROM agent_questions q JOIN agent_reviews r ON r.id=q.review_id WHERE q.id=? AND q.task_id=?', (question_id, row['task_id'])).fetchone()
                if not question or question['state'] != 'open':
                    return DeliveryReceipt('feishu', status='cancelled')
                metadata.update(card_type='judge', status='waiting_user', judge_question_id=question_id)
                with self.repository.store.connect() as db:
                    task = db.execute('SELECT rounds,max_rounds FROM auto_tasks WHERE id=?', (row['task_id'],)).fetchone()
                metadata['rounds_exhausted'] = bool(task and task['rounds'] >= task['max_rounds'])
                metadata.update(judge_question=question['question'], judge_options=json.loads(question['options']), judge_recommendation=question['recommendation'])
                metadata['details'] = [{'title': '判断依据', 'text': question['summary']}] if question['summary'] else []
            elif source.startswith('agent-judge-result:'):
                with self.repository.store.connect() as db:
                    review = db.execute('SELECT decision FROM agent_reviews WHERE id=?', (source.split(':', 1)[1],)).fetchone()
                metadata.update(card_type='judge', status='goal_completed' if review and review['decision'] == 'complete' else 'round_limit')
            elif source.startswith('agent-judge-error:'):
                metadata.update(card_type='judge', status='failed')
            elif source == 'agent-launch':
                with self.repository.store.connect() as db:
                    task = db.execute('SELECT status FROM auto_tasks WHERE id=?', (row['task_id'],)).fetchone()
                metadata.update(card_type='task', status=task['status'] if task else '')
            receipt = self.sender.send(Notification(row['legacy_id'] or row['id'], row['text'], key, recipient, metadata))
            return DeliveryReceipt('feishu', receipt.message_id, receipt.recipient)
        return DeliveryService(communication, {'feishu': send}).flush('feishu', limit, quiet=self.quiet())
