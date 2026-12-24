"""Retire accepted receipt details without allowing an old request to start again."""
import base64
from collections import defaultdict
import datetime as dt
import hashlib
import json
import time

from app.bootstrap.auxiliary_store import gauss_store
from app.bootstrap.timebase import business_now

STATUS = 'storage:retired-receipts'
_PREFIX = 'storage:receipt-digests:'
_LEAF_LIMIT = 256
_BRANCH = '*'
EXPIRED_MESSAGE = '原请求已接收，回执明细已过保留期；请查看执行记录。'


def _digest(actor, key):
    # Request keys are ASCII. The delimiter cannot occur in the key.
    return hashlib.sha256((actor + '\0' + key).encode('utf-8')).digest()


def _bucket(db, prefix):
    row = db.execute('SELECT payload FROM settings WHERE key=?', (_PREFIX + prefix,)).fetchone()
    return row[0] if row else ''


def _decode(payload):
    raw = base64.b64decode(payload, validate=True)
    if len(raw) % 32:
        raise ValueError('Invalid receipt digest bucket')
    return {raw[i:i + 32] for i in range(0, len(raw), 32)}


def _contains(db, digest, payload):
    path = digest.hex()
    length = 2
    while payload == _BRANCH:
        if length >= len(path):
            raise ValueError('Invalid receipt digest tree')
        length += 1
        payload = _bucket(db, path[:length])
    return digest in _decode(payload)


def retired(db, actor, key):
    digest = _digest(actor, key)
    return _contains(db, digest, _bucket(db, digest.hex()[:2]))


def lookup(db, actor, key):
    """Read the live receipt and first digest bucket under the same admission lock."""
    digest = _digest(actor, key)
    pid, status, run_id, message, bucket = db.execute("""
        SELECT r.pid,r.status,r.run_id,r.message,s.payload
        FROM (SELECT 1 AS marker) probe
        LEFT JOIN receipts r ON r.actor=? AND r.key=?
        LEFT JOIN settings s ON s.key=?
    """, (actor, key, _PREFIX + digest.hex()[:2])).fetchone()
    if status is not None:
        return pid, status, run_id, message
    if _contains(db, digest, bucket or ''):
        raise RuntimeError(EXPIRED_MESSAGE)
    return None


def any_retired(db, actor, keys):
    """Batch the first level only. A split bucket still uses the full lookup."""
    digests = [_digest(actor, key) for key in keys]
    buckets = {_PREFIX + digest.hex()[:2] for digest in digests}
    marks = ','.join('?' for _ in buckets)
    roots = dict(db.execute(f'SELECT key,payload FROM settings WHERE key IN ({marks})', tuple(buckets)))
    return any(_contains(db, digest, roots.get(_PREFIX + digest.hex()[:2], '')) for digest in digests)


def _write(db, prefix, payload):
    db.replace('settings', ('key', 'payload'), (_PREFIX + prefix, payload))


def _merge(db, prefix, incoming):
    payload = _bucket(db, prefix)
    if payload != _BRANCH:
        incoming = _decode(payload) | incoming
        if len(incoming) <= _LEAF_LIMIT:
            _write(db, prefix, base64.b64encode(b''.join(sorted(incoming))).decode('ascii'))
            return
        _write(db, prefix, _BRANCH)
    children = defaultdict(set)
    for item in incoming:
        children[item.hex()[:len(prefix) + 1]].add(item)
    for child, items in children.items():
        _merge(db, child, items)


def _retire_batch(cutoff, limit):
    with gauss_store('admission') as db:
        eligible = (
            "FROM receipts r WHERE r.status='accepted' AND r.created_at<? "
            "AND NOT EXISTS (SELECT 1 FROM work_requests q WHERE q.id=r.key "
            "AND q.status IN ('pending','dispatching','unknown'))")
        # Avoid blocking submissions when there is no work. Recheck eligibility
        # after taking the namespace lock, even if the probe found a candidate.
        if not db.execute(f'SELECT 1 {eligible} LIMIT 1', (cutoff,)).fetchone():
            return 0
    with gauss_store('admission') as db:
        # Same namespace lock as admission. Either both the tombstone and deletion
        # commit, or the original receipt remains authoritative.
        db.execute('BEGIN')
        rows = db.execute(
            f'SELECT r.actor,r.key {eligible} ORDER BY r.created_at LIMIT ?',
            (cutoff, limit)).fetchall()
        if rows:
            groups = defaultdict(set)
            for actor, key in rows:
                digest = _digest(actor, key)
                groups[digest.hex()[:2]].add(digest)
            for prefix, items in groups.items():
                _merge(db, prefix, items)
            db.executemany('DELETE FROM receipts WHERE actor=? AND key=?', rows)
            row = db.execute('SELECT payload FROM settings WHERE key=?', (STATUS,)).fetchone()
            total = (json.loads(row[0])['count'] if row else 0) + len(rows)
            db.replace('settings', ('key', 'payload'), (STATUS, json.dumps(
                dict(count=total, last_run=str(business_now())))))
        return len(rows)


def run(days):
    if not days:
        return 0
    cutoff = str(business_now() - dt.timedelta(days=days))
    began = time.monotonic()
    total = 0
    for _ in range(5):
        count = _retire_batch(cutoff, 32)
        total += count
        if count < 32 or time.monotonic() - began >= 2:
            break
    return total
