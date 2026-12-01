"""Additive V2 schema, shared by the workbench and standalone companion adapters."""

def initialize(db):
    statements = (
        '''CREATE TABLE IF NOT EXISTS runtime_runs (
          id TEXT PRIMARY KEY,backend TEXT NOT NULL,task_id TEXT NOT NULL,status TEXT NOT NULL,
          result TEXT NOT NULL DEFAULT '{}',error TEXT NOT NULL DEFAULT '',cost_usd REAL,
          verification TEXT NOT NULL DEFAULT 'not_verified',started_at TEXT NOT NULL,finished_at TEXT,
          cancel_requested_at TEXT,conversation_id TEXT NOT NULL DEFAULT '')''',
        '''CREATE TABLE IF NOT EXISTS runtime_attempts (
          id TEXT PRIMARY KEY,run_id TEXT NOT NULL REFERENCES runtime_runs(id) ON DELETE CASCADE,
          backend TEXT NOT NULL,model TEXT,status TEXT NOT NULL,started_at TEXT NOT NULL,
          finished_at TEXT,error TEXT NOT NULL DEFAULT '',cost_usd REAL,log_path TEXT NOT NULL DEFAULT '')''',
        '''CREATE TABLE IF NOT EXISTS runtime_verifications (
          id TEXT PRIMARY KEY,run_id TEXT NOT NULL REFERENCES runtime_runs(id) ON DELETE CASCADE,
          status TEXT NOT NULL,evidence TEXT NOT NULL,actor TEXT NOT NULL,source TEXT NOT NULL,created_at TEXT NOT NULL)''',
        '''CREATE TABLE IF NOT EXISTS result_events (
          seq INTEGER PRIMARY KEY AUTOINCREMENT,id TEXT NOT NULL UNIQUE,run_id TEXT NOT NULL,
          payload TEXT NOT NULL,created_at TEXT NOT NULL,processed_at TEXT)''',
        'CREATE INDEX IF NOT EXISTS idx_result_events_pending ON result_events(processed_at,seq)',
        '''CREATE TABLE IF NOT EXISTS message_intents (
          id TEXT PRIMARY KEY,dedup_key TEXT UNIQUE NOT NULL,kind TEXT NOT NULL,title TEXT NOT NULL,
          text TEXT NOT NULL,source TEXT NOT NULL,run_id TEXT NOT NULL DEFAULT '',task_id TEXT NOT NULL DEFAULT '',
          conversation_id TEXT NOT NULL DEFAULT '',url TEXT NOT NULL DEFAULT '',priority INTEGER NOT NULL,
          created_at TEXT NOT NULL,expires_at TEXT)''',
        '''CREATE TABLE IF NOT EXISTS message_deliveries (
          id TEXT PRIMARY KEY,message_id TEXT NOT NULL REFERENCES message_intents(id) ON DELETE CASCADE,
          channel TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'pending',attempts INTEGER NOT NULL DEFAULT 0,
          target TEXT,receipt TEXT,error TEXT NOT NULL DEFAULT '',available_at TEXT NOT NULL,lease_until TEXT,
          expires_at TEXT,updated_at TEXT NOT NULL,legacy_id TEXT UNIQUE,UNIQUE(message_id,channel))''',
        'CREATE INDEX IF NOT EXISTS idx_deliveries_ready ON message_deliveries(channel,status,available_at)',
        '''CREATE TABLE IF NOT EXISTS message_suppressions(task_id TEXT PRIMARY KEY,created_at TEXT NOT NULL,reason TEXT NOT NULL)''',
        '''CREATE TABLE IF NOT EXISTS delivery_attempts (
          id TEXT PRIMARY KEY,delivery_id TEXT NOT NULL REFERENCES message_deliveries(id) ON DELETE CASCADE,
          number INTEGER NOT NULL,status TEXT NOT NULL,started_at TEXT NOT NULL,finished_at TEXT,
          target TEXT,receipt TEXT,error TEXT NOT NULL DEFAULT '',UNIQUE(delivery_id,number))''',
        '''CREATE TABLE IF NOT EXISTS conversations (
          id TEXT PRIMARY KEY,source TEXT NOT NULL,actor TEXT NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL)''',
        '''CREATE TABLE IF NOT EXISTS conversation_messages (
          id TEXT PRIMARY KEY,conversation_id TEXT NOT NULL REFERENCES conversations(id),role TEXT NOT NULL,
          text TEXT NOT NULL,request_id TEXT NOT NULL,refs TEXT NOT NULL DEFAULT '{}',created_at TEXT NOT NULL,
          UNIQUE(conversation_id,request_id,role))''',
        '''CREATE TABLE IF NOT EXISTS action_requests (
          id TEXT PRIMARY KEY,conversation_id TEXT NOT NULL,request_id TEXT NOT NULL,name TEXT NOT NULL,
          args_hash TEXT NOT NULL,status TEXT NOT NULL,result TEXT,error TEXT NOT NULL DEFAULT '',created_at TEXT NOT NULL)''',
        'CREATE INDEX IF NOT EXISTS idx_actions_conversation ON action_requests(conversation_id,created_at)',
    )
    statements += ('''CREATE TABLE IF NOT EXISTS message_metadata (
        message_id TEXT PRIMARY KEY REFERENCES message_intents(id) ON DELETE CASCADE,
        payload TEXT NOT NULL DEFAULT '{}')''',)
    for statement in statements:
        db.execute(statement)

    from core.location import SCHEMA as location_schema, COMPUTER_SCHEMA
    db.execute(location_schema)
    db.execute(COMPUTER_SCHEMA)
