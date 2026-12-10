"""One elected scheduler for a cluster, using database time and a fencing epoch."""
import json
import os
from contextlib import contextmanager

from app.bootstrap.admission import store

KEY = 'cluster:scheduler-leader'
TTL = 30


class LeaseLost(RuntimeError):
    pass


def _read(db):
    row = db.execute('SELECT payload FROM settings WHERE key=? FOR UPDATE', (KEY,)).fetchone()
    now = float(db.execute('SELECT EXTRACT(EPOCH FROM clock_timestamp())').fetchone()[0])
    return (json.loads(row[0]) if row else {}), now


def renew(owner):
    """Return the epoch only to the current owner. Expired ownership always gets a new epoch."""
    with store() as db:
        db.execute('BEGIN')
        lease, now = _read(db)
        expired = lease.get('until', 0) <= now
        if not expired and lease['owner'] != owner:
            return None
        epoch = lease.get('epoch', 0) + int(expired)
        db.replace('settings', ('key', 'payload'),
                   (KEY, json.dumps(dict(owner=owner, epoch=epoch, until=now + TTL))))
        return epoch


@contextmanager
def dispatch_fence():
    """Serialize a bounded remote submission against takeover of the scheduler lease."""
    owner = os.environ.get('WFS_SCHEDULER_LEASE_OWNER')
    if not owner:
        if os.environ.get('WFS_SCHEDULER_HA') == 'true':
            raise LeaseLost('未取得调度器租约。')
        yield
        return
    with store() as db:
        lease, now = _read(db)
        if (lease.get('owner') != owner or str(lease.get('epoch')) != os.environ.get('WFS_SCHEDULER_EPOCH')
                or lease.get('until', 0) <= now):
            raise LeaseLost('调度器租约已失效。')
        yield
