"""Bind operator notes to the observed incident, independently of navigation keys."""
import hashlib
import json
import threading
import uuid

from app.bootstrap import admission


_lock = threading.Lock()
_observed = {}
_ADMIN_ONLY = {'downtime', 'scheduled-recovery', 'queue-resource', 'disk', 'queue-backlog-initial'}
_GROUPS = {'queue-unknown', 'queue-pending', 'queue-expired',
           'alerts-unknown', 'alerts-pending', 'alerts-failed'}


def _members(db, key, since):
    # A count, timestamp or first row cannot distinguish simultaneous requests
    # or two equally sized sets. Never acknowledge a partial membership list.
    if key == 'queue-expired':
        sql = "SELECT id,status FROM work_requests WHERE status IN ('expired','rejected') AND created_at>=?"
        params = (since,)
    else:
        group, status = key.split('-', 1)
        table = 'work_requests' if group == 'queue' else 'wfs_notifications'
        sql = f'SELECT id,status FROM {table} WHERE status=?'
        params = (status,)
    return sorted(tuple(row) for row in db.execute(sql + ' LIMIT 101', params))


def _observations(issues, admin):
    # Live signals (e.g. free disk) have no durable record. A recovery or a
    # scheduler restart ends the observation. Viewer polls omit admin signals.
    active = {item['key'] for item in issues if item.pop('observe', False)
              or ('scope' not in item and (item['key'] in _ADMIN_ONLY or item['key'] == 'scheduler-progress'))}
    with _lock:
        for key in set(_observed) - active:
            if admin or key not in _ADMIN_ONLY:
                del _observed[key]
        for key in active:
            if key not in _observed:
                _observed[key] = uuid.uuid4().hex
        return dict(_observed)


def attach(issues, admin, since, limit=100):
    """Only read settings for the bounded page. The key submitted by a stale
    form remains bound to the old members, even if the group changed meanwhile.
    """
    observations = _observations(issues, admin)
    page = issues[:limit]
    if not page:
        return page
    with admission.store() as db:
        keys = []
        for item in page:
            key = item['key']
            scope = item.pop('scope', observations.get(key))
            if key in _GROUPS:
                scope = _members(db, key, since)
                count = item.pop('member_count')
                if len(scope) > 100 or len(scope) != count:
                    item.update(can_annotate=False, resolution={})
                    continue
            if scope is not None:
                raw = json.dumps([key, scope], default=str, sort_keys=True).encode()
                item['resolution_key'] = 'event-' + hashlib.sha256(raw).hexdigest()
            keys.append('issue:' + item.get('resolution_key', key))
        handled = {}
        if keys:
            marks = ','.join('?' for _ in keys)
            handled = dict(db.execute(f'SELECT key,payload FROM settings WHERE key IN ({marks})', keys))
    for item in page:
        lookup = 'issue:' + item.get('resolution_key', item['key'])
        item['resolution'] = json.loads(handled.get(lookup, '{}'))
    return page
