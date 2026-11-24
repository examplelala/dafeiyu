"""Communication policy and per-channel delivery; no execution or platform imports."""
import hashlib
import json

from .contracts import MessageIntent


def identity(value):
    return hashlib.sha256(value.encode()).hexdigest()


class CommunicationPolicy:
    def channels(self, kind, notify=True):
        if kind == 'reminder':
            return ('web', 'feishu', 'desktop')
        return ('web', 'feishu', 'desktop') if notify else ('web',)

    def allowed(self, delivery, stamp, quiet=False):
        if delivery.get('expires_at') and delivery['expires_at'] <= stamp:
            return 'expired'
        try:
            metadata = json.loads(delivery.get('metadata') or '{}')
        except (ValueError, TypeError):
            metadata = {}
        urgent = delivery.get('source') == 'local-window' and metadata.get('urgent') is True
        if quiet and not urgent and (delivery['channel'] == 'desktop' or delivery['kind'] != 'reminder'):
            return 'quiet'
        return None


class CommunicationService:
    def __init__(self, repository, clock, policy=None):
        self.repository, self.store, self.clock = repository, repository.store, clock
        self.policy = policy or CommunicationPolicy()

    def publish(self, intent):
        if not isinstance(intent, MessageIntent) or not intent.key or not intent.text.strip():
            raise ValueError('发言意图无效')
        return self.repository.publish(intent)

    def messages(self, run_id=None, limit=100, kinds=None):
        return self.repository.messages(run_id, limit, kinds)

    def next_pending(self):
        return self.repository.next_pending()


class DeliveryService:
    """Channel orchestration; repositories own transactions, adapters own protocol IO."""
    def __init__(self, communications, adapters=None):
        self.communication, self.adapters = communications, adapters or {}

    def claim(self, channel, quiet=False, message_id=None):
        return self.communication.repository.claim_delivery(channel, quiet, message_id, self.communication.policy)

    def finish(self, row, status, error='', target=None, receipt=None):
        return self.communication.repository.finish_delivery(row, status, error, target, receipt)

    def flush(self, channel, limit=10, quiet=False, message_id=None):
        result = {'sent': [], 'errors': []}
        adapter = self.adapters.get(channel)
        if adapter is None:
            return result
        for _ in range(limit):
            row = self.claim(channel, quiet, message_id)
            if not row:
                break
            try:
                receipt = adapter(row)
                self.finish(row, receipt.status, target=receipt.target, receipt=receipt.message_id)
                result.setdefault('sent' if receipt.status in ('sent','accepted') else 'skipped', []).append(row.get('legacy_id') or row['id'])
            except Exception as exc:
                # An arbitrary transport exception cannot establish non-delivery.
                uncertain = getattr(exc, 'uncertain', not isinstance(exc, FileNotFoundError))
                status = 'unknown' if uncertain else 'retry' if row['attempts'] < 3 else 'failed'
                self.finish(row, status, str(exc))
                result['errors'].append({'id': row.get('legacy_id') or row['id'], 'status': status, 'error': str(exc)})
        return result
