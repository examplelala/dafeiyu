"""Record a manual item status change."""


def update(ctx, args):
    from progress import record_progress
    body = {
        "item_id": args["item_id"], "action": args["action"],
        "request_key": args["request_key"], "observed_at": args["observed_at"],
        "evidence": args.get("evidence") or "通过能力层更新",
        "source": args.get("source") or "capability",
    }
    for key in ("notify_at", "not_before", "deadline"):
        if args.get(key):
            body[key] = args[key]
    return record_progress(ctx.store, body, apply=True, origin="capability")
