"""Read-only aggregates for the dashboard, independent of paginated history."""
import datetime as dt

from .settings import TZ


def execution_metrics(store, stamp=None):
    stamp = (stamp or dt.datetime.now(TZ)).astimezone(TZ)
    dates = [(stamp.date() - dt.timedelta(days=i)).isoformat() for i in range(6, -1, -1)]
    days = {day: {'date': day, 'ai': 0, 'scheduled': 0, 'failed': 0} for day in dates}
    with store.connect() as db:
        for table, key in [('auto_turns', 'ai'), ('work_runs', 'scheduled')]:
            for row in db.execute('SELECT started_at,status FROM ' + table + ' WHERE started_at>=?', ((stamp.date()-dt.timedelta(days=7)).isoformat(),)):
                # Normalize offsets instead of relying on a timestamp's written date.
                try:
                    day = dt.datetime.fromisoformat(row['started_at'].replace('Z', '+00:00')).astimezone(TZ).date().isoformat()
                except (ValueError, TypeError):
                    continue
                if day in days:
                    days[day][key] += 1
                    days[day]['failed'] += int(row['status'] in ('failed', 'interrupted'))
        ai_total = db.execute('SELECT COALESCE(SUM(rounds),0) FROM auto_tasks').fetchone()[0]
    return {'days': list(days.values()), 'ai_total': ai_total,
            'week_total': sum(d['ai'] + d['scheduled'] for d in days.values()),
            'week_failed': sum(d['failed'] for d in days.values())}
