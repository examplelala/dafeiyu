"""Small background-only balance reader for the local WorkBuddy Manager."""
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import threading
import time
import urllib.error
import urllib.request


MANAGER = 'http://127.0.0.1:17864'
REFRESH_SECONDS = 60


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def request_json(route, token, *, post=False):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    request = urllib.request.Request(MANAGER + route, data=b'{}' if post else None,
        headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'})
    with opener.open(request, timeout=20) as response:
        body = response.read(2 * 1024 * 1024 + 1)
    if len(body) > 2 * 1024 * 1024:
        raise ValueError('Manager response too large')
    return json.loads(body)


def _sum_balances(groups, results, now):
    """Deduplicate accounts across pools; unknown balances never become zero."""
    values, dates, failed_groups = {}, {}, 0
    for group in groups:
        result = results.get(str(group.get('id')))
        if not isinstance(result, dict) or not isinstance(result.get('credits'), dict):
            failed_groups += 1
            continue
        meta = result.get('meta') if isinstance(result.get('meta'), dict) else {}
        for uid, value in result['credits'].items():
            if not isinstance(uid, str) or not uid:
                raise ValueError('Invalid Manager account')
            if value is None:
                values.setdefault(uid, None)
                continue
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError('Invalid Manager balance')
            amount = Decimal(str(value))
            if not amount.is_finite():
                raise ValueError('Invalid Manager balance')
            item = meta.get(uid, {})
            age = item.get('cache_age') if isinstance(item, dict) else None
            if age is not None and (isinstance(age, bool) or not isinstance(age, (int, float)) or age < 0):
                age = None
            at = now - (age or 0)
            if values.get(uid) is None or at >= dates.get(uid, 0):
                values[uid], dates[uid] = amount, at
    known = [value for value in values.values() if value is not None]
    missing = len(values) - len(known)
    if not known and (missing or failed_groups):
        raise ValueError('No usable Manager balance')
    amount = sum(known, Decimal(0))
    if abs(amount) > Decimal('1e15'):
        raise ValueError('Invalid Manager balance')
    total = int(amount) if amount == amount.to_integral_value() else float(amount)
    return {'status': 'partial' if missing or failed_groups else 'ready', 'balance': total,
            'accounts': len(known), 'missing_accounts': missing, 'failed_groups': failed_groups,
            'updated_at': min(dates.values()) if dates else now, 'fetched_at': now,
            'error': None}


def balance_summary(groups, results, now):
    """Use Manager's account realm, never pool names, to separate the balances."""
    combined = {}
    for identity, result in results.items():
        if not isinstance(result, dict) or not isinstance(result.get('credits'), dict):
            combined[identity] = result
            continue
        classifications = result.get('realms') if isinstance(result.get('realms'), dict) else {}
        meta = result.get('meta') if isinstance(result.get('meta'), dict) else {}
        credits, metadata = {}, {}
        for uid, value in result['credits'].items():
            if not isinstance(uid, str) or not uid:
                raise ValueError('Invalid Manager account')
            realm = classifications.get(uid) if classifications.get(uid) in ('cn', 'global') else 'unknown'
            key = realm + ':' + uid
            credits[key], metadata[key] = value, meta.get(uid, {})
        combined[identity] = dict(result, credits=credits, meta=metadata)
    total = _sum_balances(groups, combined, now)
    realms = {}
    for realm in ('cn', 'global', 'unknown'):
        selected = {}
        for group in groups:
            identity = str(group.get('id'))
            result = results.get(identity)
            if not isinstance(result, dict) or not isinstance(result.get('credits'), dict):
                selected[identity] = None
                continue
            classifications = result.get('realms') if isinstance(result.get('realms'), dict) else {}
            credits = {uid: value for uid, value in result['credits'].items()
                       if (classifications.get(uid) if classifications.get(uid) in ('cn', 'global') else 'unknown') == realm}
            selected[identity] = dict(result, credits=credits)
        try:
            realms[realm] = _sum_balances(groups, selected, now)
        except ValueError:
            missing = len({uid for result in selected.values() if isinstance(result, dict)
                           for uid, value in result['credits'].items() if value is None})
            realms[realm] = {'status': 'error', 'balance': None, 'accounts': 0,
                             'missing_accounts': missing, 'updated_at': None, 'fetched_at': now,
                             'error': '暂时无法读取此版本积分'}
    unknown = realms['unknown']
    if unknown['accounts'] or unknown['missing_accounts']:
        total['status'] = 'partial'
        for realm in ('cn', 'global'):
            row = realms[realm]
            if row['status'] == 'ready':
                row['status'] = 'partial'
            if not row['accounts']:
                row['balance'] = None
    total['realms'] = realms
    return total


def read_balance(token, get=request_json):
    data = get('/api/upstreams', token)
    items = data.get('items') if isinstance(data, dict) else None
    if not isinstance(items, list) or len(items) > 50 or any(not isinstance(item, dict) for item in items):
        raise ValueError('Invalid Manager upstreams')
    # Match the accounts actually managed by enabled local pools. A remote-only
    # upstream has no local accounts to query through the Manager balance API.
    groups = [item for item in items if item.get('enabled', True) and
              (item.get('is_default') or item.get('auth_dir'))]
    results = {}
    for group in groups:
        identity = group.get('id')
        if identity is not None and (isinstance(identity, bool) or not isinstance(identity, int)):
            raise ValueError('Invalid Manager upstream id')
        route = '/api/accounts/refresh-credits?force=false'
        if identity is not None:
            route += '&upstream_id=' + str(identity)
        try:
            suffix = '' if identity is None else '?upstream_id=' + str(identity)
            listing = get('/api/accounts' + suffix, token)
            accounts = listing.get('accounts') if isinstance(listing, dict) else None
            if not isinstance(accounts, list):
                raise ValueError('Invalid Manager account list')
            realms = {account['uid']: account.get('realm') for account in accounts
                      if isinstance(account, dict) and isinstance(account.get('uid'), str)}
            # force=false uses Manager's existing 60-second upstream cache and
            # is explicitly available to readonly management tokens.
            result = get(route, token, post=True)
            results[str(identity)] = dict(result, realms=realms)
        except (OSError, ValueError):
            results[str(identity)] = None
    return balance_summary(groups, results, time.time())


class ManagerCredits:
    def __init__(self, base, *, loader=read_balance, clock=time.monotonic):
        self.key_path = Path(base) / 'manager-readonly.key'
        self.loader, self.clock = loader, clock
        self._lock = threading.Lock()
        self._attempt = None
        self._running = False
        self._closed = False
        self._data = {'status': 'loading', 'balance': None, 'accounts': 0,
                      'missing_accounts': 0, 'failed_groups': 0,
                      'updated_at': None, 'fetched_at': None, 'error': None, 'realms': {}}

    def snapshot(self):
        with self._lock:
            now = self.clock()
            if not self._closed and not self._running and (self._attempt is None or now - self._attempt >= REFRESH_SECONDS):
                self._attempt, self._running = now, True
                threading.Thread(target=self._refresh, daemon=True).start()
            return dict(self._data, refreshing=self._running)

    def _refresh(self):
        try:
            token = self.key_path.read_text(encoding='utf-8-sig').strip()
            if not token.startswith('wbt_'):
                raise ValueError('Management token required')
            data = self.loader(token)
        except FileNotFoundError:
            data = {'status': 'unconfigured', 'error': '积分连接尚未配置'}
        except urllib.error.HTTPError as exc:
            data = {'status': 'error', 'error': '积分连接需要更新' if exc.code in (401, 403) else '暂时无法读取积分'}
        except (OSError, ValueError, InvalidOperation):
            data = {'status': 'error', 'error': '暂时无法读取积分'}
        except Exception:
            # Never leak response bodies, account identifiers or tokens to the UI.
            data = {'status': 'error', 'error': '暂时无法读取积分'}
        with self._lock:
            if not self._closed:
                if data['status'] in ('ready', 'partial'):
                    # One version can fail while the other succeeds. Preserve its
                    # last balance with a stale marker instead of showing zero.
                    previous = self._data.get('realms', {})
                    for realm, row in data.get('realms', {}).items():
                        old = previous.get(realm, {})
                        if row.get('balance') is None and old.get('balance') is not None:
                            data['realms'][realm] = dict(old, status='stale', error=row.get('error'))
                    self._data = data
                else:
                    self._data.update(data)
                    if self._data['balance'] is not None:
                        self._data['status'] = 'stale'
                    self._data['realms'] = {realm: dict(row, status='stale' if row.get('balance') is not None else 'error',
                                                       error=data.get('error'))
                                             for realm, row in self._data.get('realms', {}).items()}
            self._running = False

    def close(self):
        with self._lock:
            self._closed = True
