"""Schedule a query or notification, or cancel an existing task."""


def create(ctx, args):
    return ctx.service.create(args, origin="capability", invocation=ctx.invocation)


def cancel(ctx, args):
    return ctx.service.cancel(args["task_id"])


def delete_task(ctx, args):
    if not ctx.repository.delete_task(args["task_id"]):
        raise ValueError("任务不存在或已经删除")
    return {"deleted": True, "task_id": args["task_id"]}


def delete_schedule(ctx, args):
    if not ctx.repository.delete_schedule(args["id"]):
        raise ValueError("没有这个定时计划")
    return {"deleted": True, "id": args["id"]}


def create_daily(ctx, args):
    return ctx.repository.create_daily_schedule(args["title"], args["text"], args["times"])


def update_daily(ctx, args):
    return ctx.repository.update_schedule_times(args["id"], args["times"], create=False)
