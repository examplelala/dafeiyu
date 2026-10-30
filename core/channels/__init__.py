"""The single outbound registry: nothing else may talk to a channel API."""
from .base import SendError

__all__ = ["SendError", "send"]


def send(channel, text, key="", **kwargs):
    """Deliver one message. Returns core.contracts.Receipt."""
    if channel == "feishu":
        from . import feishu
        return feishu.send_text(text, key, **kwargs)
    raise SendError("未知的通知通道：" + str(channel))
