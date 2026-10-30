"""Ordered model fallback, shared cooldowns and observable attempts; no implicit models."""
import datetime as dt
import re

from .settings import TZ, now, parse_time

MODEL_OPTIONS = [
    {'id':'cn:deepseek-v4.1-flash','label':'DeepSeek V4.1 Flash'},
    {'id':'cn:glm-5.3-flash','label':'GLM 5.3 Flash'},
    {'id':'cn:hy4-preview','label':'Hy4 preview'},
]
DEFAULT_FALLBACKS = ['cn:glm-5.3-flash', 'cn:hy4-preview']


def model_chain(config, primary=None):
    primary = primary or config['model']
    models = [primary]
    if config.get('fallback_enabled',True):
        for model in config.get('fallback_models',DEFAULT_FALLBACKS):
            if model not in models:
                models.append(model)
    return models


def can_fallback(error):
    message = str(error)
    if re.search(r'\b(?:401|403)\b|authentication_error|invalid.api.key|permission.denied|budget|预算|指定模型不一致|会话.ID|取消',message,re.I):
        return False
    return bool(re.search(r'\b(?:429|502|503|504|6004|11102)\b|no_healthy_account|temporarily unavailable|rate.limit|overloaded|频率限制|限流|模型.*不可用|model.*unavailable|service info not found',message,re.I))


def cooldown_until(error, stamp=None):
    stamp = stamp or dt.datetime.now(TZ)
    match = re.search(r'(20\d\d-\d\d-\d\d)[ T](\d\d:\d\d:\d\d)(?:\s*UTC\+8)?',str(error))
    if match:
        try:
            reset = dt.datetime.fromisoformat(match[1]+'T'+match[2]).replace(tzinfo=TZ)
            if stamp < reset <= stamp+dt.timedelta(days=7):
                return reset
        except ValueError:
            pass
    return stamp + dt.timedelta(minutes=15)


class ModelFallback:
    def __init__(self, store):
        self.store = store
        with store.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS model_cooldowns (model TEXT PRIMARY KEY,until_at TEXT NOT NULL,reason TEXT NOT NULL,updated_at TEXT NOT NULL)')

    def ready(self, models, stamp=None):
        stamp = stamp or dt.datetime.now(TZ)
        with self.store.connect() as db:
            states = {r['model']:dict(r) for r in db.execute('SELECT * FROM model_cooldowns')}
        return [m for m in models if m not in states or parse_time(states[m]['until_at'])<=stamp]

    def defer(self, model, error):
        until = cooldown_until(error).isoformat(timespec='seconds')
        with self.store.connect() as db:
            db.execute('INSERT INTO model_cooldowns VALUES(?,?,?,?) ON CONFLICT(model) DO UPDATE SET until_at=excluded.until_at,reason=excluded.reason,updated_at=excluded.updated_at',(model,until,str(error)[-1200:],now()))
        return until

    def success(self, model):
        with self.store.connect() as db:
            db.execute('DELETE FROM model_cooldowns WHERE model=?',(model,))

    def next_ready(self, models):
        with self.store.connect() as db:
            times = [r['until_at'] for r in db.execute('SELECT * FROM model_cooldowns') if r['model'] in models]
        return min(times,key=parse_time) if times else now()

    def snapshot(self, config):
        with self.store.connect() as db:
            rows = [dict(r) for r in db.execute('SELECT * FROM model_cooldowns') if parse_time(r['until_at'])>dt.datetime.now(TZ)]
        return {'chain':model_chain(config),'options':MODEL_OPTIONS,'cooldowns':rows}
