"""Create a one-shot reminder at a chosen time."""


def create(ctx, args):
    return ctx.service.create({
        "title": args["title"], "action": "notify", "text": args["text"],
        "execute_at": args["at"], "notify": True, "max_attempts": 1,
        "item_id": args.get("item_id"),
        "request_key": args.get('request_key'),
    }, origin="capability", internal=True, invocation=ctx.invocation)
