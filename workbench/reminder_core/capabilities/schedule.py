"""Schedule a query or notification, or cancel an existing task."""


def create(ctx, args):
    return ctx.service.create(args, origin="capability")


def cancel(ctx, args):
    return ctx.service.cancel(args["task_id"])
