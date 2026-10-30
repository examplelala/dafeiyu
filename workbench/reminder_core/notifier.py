"""Self-only Feishu sender and notification outbox dispatcher."""
import datetime as dt
import json
from pathlib import Path
import shlex

from feishu import wsl
from .contracts import Notification, Receipt
from .settings import TZ


def notify_channel(store_path):
    """Per-deployment switch kept next to the database so tests stay isolated."""
    try:
        value = json.loads((Path(store_path).parent / "notify-channel.json").read_text("utf-8-sig"))
        return value.get("channel", "feishu")
    except Exception:
        return "feishu"


class SendError(RuntimeError):
    def __init__(self, message, uncertain=False):
        super().__init__(message)
        self.uncertain = uncertain


class FeishuSelfSender:
    def _call(self, args, mutation=False):
        proc = wsl(" ".join(shlex.quote(str(x)) for x in ["lark-cli"] + args), timeout=120)
        try:
            output = json.loads((proc.stdout or proc.stderr or "").strip())
        except ValueError:
            raise SendError("飞书响应无法解析", uncertain=mutation) from None
        if proc.returncode or output.get("ok") is False:
            error = output.get("error") or {}
            known_rejection = error.get("type") in ("authorization", "authentication", "validation", "permission", "confirmation")
            raise SendError(json.dumps(error, ensure_ascii=False), uncertain=mutation and not known_rejection)
        return output

    def resolve_self(self):
        auth = self._call(["auth", "status", "--json", "--verify"])
        user = auth.get("identities", {}).get("user", {})
        if not user.get("verified") or not user.get("openId"):
            raise SendError("当前用户身份未通过验证，未发送通知")
        return user["openId"]

    def send(self, notification):
        if not notification.recipient:
            raise SendError("没有固定的本人收件人，未发送")
        data = self._call(["im", "+messages-send", "--as", "bot", "--user-id", notification.recipient,
                           "--text", notification.text, "--idempotency-key", notification.idempotency_key, "--json"], mutation=True)
        body = data.get("data") or {}
        message_id = body.get("message_id") or (body.get("message") or {}).get("message_id")
        if not message_id:
            raise SendError("发送响应未返回消息 ID，结果待核对", uncertain=True)
        return Receipt(message_id, notification.recipient)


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
                if notify_channel(self.repository.store.path) == "fish":
                    self.repository.notification_state(row, "redirected", "已由小鱼接管，不重复发送")
                    result.setdefault("redirected", []).append(row["id"])
                    continue
                recipient = self.sender.resolve_self()
                if row["recipient"] and row["recipient"] != recipient:
                    raise SendError("当前登录用户发生变化，未向其他账号发送", uncertain=True)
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
