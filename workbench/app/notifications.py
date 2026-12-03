"""Read-only notification projection over the shared durable outbox."""
import json
import re


def recent_notifications(store, limit=30):
    limit = max(1, min(50, int(limit)))
    with store.connect() as db:
        messages = [dict(row) for row in db.execute(
            "SELECT id,kind,title,text,run_id,task_id,created_at FROM message_intents "
            "WHERE kind != 'proactive' ORDER BY rowid DESC LIMIT ?", (limit,))]
        for message in messages:
            message['text'] = message['text'][:4000]
            message['deliveries'] = [dict(row) for row in db.execute(
                'SELECT channel,status FROM message_deliveries WHERE message_id=?', (message['id'],))]
            row = db.execute('SELECT payload FROM message_metadata WHERE message_id=?', (message['id'],)).fetchone()
            try:
                metadata = json.loads(row['payload']) if row else {}
            except (ValueError, TypeError):
                metadata = {}
            window_id = metadata.get('window_id', '') if isinstance(metadata, dict) else ''
            message['destination'] = ({'window_id': window_id} if re.fullmatch(r'[a-f0-9]{32}', str(window_id))
                                      else {'run_id': message['run_id']} if message['run_id'] else {})
    return {'notifications': messages}
