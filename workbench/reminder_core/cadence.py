"""How often one item may reach the user, across every reminder channel.

A calendar reminder and a timed Feishu message are two channels for the same
purpose, so both are counted together here:

1. One pending reminder per item: the next one waits until the last went out.
2. No calendar reminder and message for the same item within 24 hours.
3. Items without a fixed deadline ("waiting for a notice") get at most one
   reminder every 3 days, and stop after 2 reminders without any progress;
   the item is then shown as needing the user's decision.

Pure rules over an open connection; callers decide what to do with a refusal.
"""
import datetime as dt

from .settings import TZ, parse_time

CROSS_CHANNEL = dt.timedelta(hours=24)
WAIT_SPACING = dt.timedelta(days=3)
MAX_UNANSWERED = 2
CALENDAR_LIVE = ('scheduled', 'legacy', 'creating', 'uncertain')
MESSAGE_PENDING = ('pending', 'ready', 'running', 'retry', 'paused')
MESSAGE_SENT = ('completed',)
NEEDS_DECISION = '已提醒 %d 次仍无进展，停止提醒，等你决定' % MAX_UNANSWERED


def _table(db, name):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()


def events(db, item_id):
    """Every reminder this item has had or will have, as (time, channel, pending)."""
    rows = []
    for r in db.execute("SELECT notify_at,status FROM reminders WHERE item_id=?", (item_id,)):
        if r['status'] in CALENDAR_LIVE:
            rows.append({'at': parse_time(r['notify_at']), 'channel': 'calendar', 'status': r['status']})
    if _table(db, 'work_tasks'):
        for r in db.execute("SELECT execute_at,status FROM work_tasks WHERE item_id=? AND action='notify'", (item_id,)):
            if r['status'] in MESSAGE_PENDING + MESSAGE_SENT:
                rows.append({'at': parse_time(r['execute_at']), 'channel': 'message', 'status': r['status']})
    return rows


def _item(db, item_id):
    return db.execute("SELECT deadline,progress_at,created_at,status FROM items WHERE item_id=?",
                      (item_id,)).fetchone()


def _unanswered(item, history, stamp):
    since = parse_time(item['progress_at'] or item['created_at'])
    return [e for e in history if since < e['at'] <= stamp]


def refusal(db, item_id, at, channel, stamp, deadline=None):
    """Why a new `channel` reminder for item_id at `at` must not be created, or None."""
    if not item_id:
        return None
    history = events(db, item_id)
    pending = [e for e in history if e['at'] > stamp]
    if pending:
        first = min(e['at'] for e in pending)
        return '该事项已有待发提醒（%s），发出后再安排下一次' % first.strftime('%m-%d %H:%M')
    for e in history:
        if e['channel'] != channel and abs(e['at'] - at) < CROSS_CHANNEL:
            return '24 小时内已有%s提醒，不再用另一种方式重复提醒' % ('日历' if e['channel'] == 'calendar' else '消息')
    item = _item(db, item_id)
    if item is None or (deadline or item['deadline']):
        return None
    if len(_unanswered(item, history, stamp)) >= MAX_UNANSWERED:
        return NEEDS_DECISION
    recent = [e['at'] for e in history if abs(e['at'] - at) < WAIT_SPACING]
    if recent:
        return '等通知类事项至少间隔 3 天提醒一次（上次 %s）' % max(recent).strftime('%m-%d %H:%M')
    return None


def needs_decision(db, item, stamp=None):
    """An open, deadline-free item that was reminded twice without progress."""
    stamp = stamp or dt.datetime.now(TZ)
    if item['status'] != 'open' or item['deadline']:
        return False
    return len(_unanswered(item, events(db, item['item_id']), stamp)) >= MAX_UNANSWERED
