"""Send a message to the owner (L2: callers must confirm first)."""


def send(ctx, args):
    if ctx and ctx.communication:
        from core.contracts import MessageIntent
        import uuid
        key = args.get('key') or (ctx.invocation.request_id if ctx.invocation else '') or uuid.uuid4().hex
        identifier = ctx.communication.publish(MessageIntent(key='direct:' + key, kind='direct', title='发给本人的消息',
            text=args['text'], channels=('web','feishu'), source='capability',
            conversation_id=ctx.invocation.conversation_id if ctx.invocation else '', priority=0))
        return {'channel':'feishu','id':identifier,'status':'pending'}
    from core.channels import send
    receipt = send("feishu", args["text"], args.get("key", ""))
    return {"channel": receipt.channel, "message_id": receipt.message_id, "at": receipt.at}
