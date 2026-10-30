"""Send a message to the owner (L2: callers must confirm first)."""


def send(ctx, args):
    from core.channels import send
    receipt = send("feishu", args["text"], args.get("key", ""))
    return {"channel": receipt.channel, "message_id": receipt.message_id, "at": receipt.at}
