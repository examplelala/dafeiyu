"""Notification outbox dispatcher; delivery goes through the shared channel."""
import datetime as dt
import json
from pathlib import Path

from core.channels import SendError, feishu as feishu_channel
from .contracts import Notification, Receipt
from .settings import TZ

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
        receipt = self.channel.send_text(notification.text, notification.idempotency_key)
        return Receipt(receipt.message_id, notification.recipient)


class NotificationDispatcher:
    def __init__(self, repository, sender=None, clock=None):
        self.repository = repository
        self.sender = sender or FeishuSelfSender()
        self.clock = clock or (lambda: dt.datetime.now(TZ))

    def flush(self, limit=10):
        result = {"sent": [], "errors": []}
        for _ in range(limit):
            stamp = self.clock()
            row = self.repository.claim_notification(stamp)
            if not row:
                break
            try:
                if notify_channel(self.repository.store.path) == "off":
                    self.repository.notification_state(row, "cancelled", "通知通道已关闭")
                    result.setdefault("skipped", []).append(row["id"])
                    continue
                recipient = self.sender.resolve_self()
                if row["recipient"] and row["recipient"] != recipient:
                    raise SendError("收件会话发生变化，未向其他会话发送", uncertain=True)
                self.repository.pin_recipient(row, recipient)
                receipt = self.sender.send(Notification(row["id"], row["text"], row["dedup_key"], recipient))
                self.repository.notification_state(row, "sent", recipient=recipient, message_id=receipt.message_id)
                result["sent"].append(row["id"])
            except Exception as exc:
                uncertain = isinstance(exc, SendError) and exc.uncertain
                state = "unknown" if uncertain else "retry" if row["attempts"] < 3 else "failed"
                retry = (stamp + dt.timedelta(minutes=2)).isoformat(timespec="seconds")
                self.repository.notification_state(row, state, str(exc), retry_at=retry)
                result["errors"].append({"id": row["id"], "status": state, "error": str(exc)})
        return result
