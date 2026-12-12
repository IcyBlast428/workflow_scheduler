"""Platform connection counts for one isolated dispatch replay process."""
import os
import threading
from unittest.mock import patch

from sqlalchemy import event

from app.bootstrap import platform_pool


class PoolProbe:
    """Measure the exact overlap of SQLAlchemy leases, including short checkouts."""

    def __init__(self):
        self._lock = threading.Lock()
        self._active = set()
        self._peak = 0
        self._pools = []
        self._final = None
        self._disconnect = False
        self._failed_record = None
        self._replaced = False
        self.reconnected = False

    def disconnect_next(self):
        """Close just one benchmark connection before the platform checkout health check."""
        with self._lock:
            if not self._pools or self._active or self._final is not None:
                raise RuntimeError('Disconnect probe requires an idle disposable replay pool')
            self._disconnect = True
            self._replaced = self.reconnected = False

    def _checkout(self, connection, record, proxy):
        with self._lock:
            self._active.add(record)
            self._peak = max(self._peak, len(self._active))
            disconnect, self._disconnect = self._disconnect, False
            if disconnect:
                self._failed_record = record
            elif record is self._failed_record:
                self._replaced = True
        if disconnect:
            connection.close()

    def _checkin(self, connection, record):
        with self._lock:
            self._active.discard(record)
            if record is self._failed_record:
                # A failed replacement also emits checkin, with no DBAPI handle.
                self.reconnected = self._replaced and connection is not None
                self._failed_record = None

    def _create(self, *args, **kwargs):
        pool = self._factory(*args, **kwargs)
        event.listen(pool, 'checkout', self._checkout)
        event.listen(pool, 'checkin', self._checkin)
        self._pools.append(pool)
        return pool

    def __enter__(self):
        if (os.environ.get('WFS_POSTGRES_TEST') != 'true'
                or not os.environ.get('WFS_DB_ID', '').startswith('wfstest_test_')):
            raise RuntimeError('Pool measurement requires a disposable PostgreSQL test schema')
        previous = platform_pool._payload()['pools']
        if any(pool['in_use'] or pool['waiting'] for pool in previous):
            raise RuntimeError('Cannot reset a busy platform connection pool')
        # Schema initialization can leave an idle Web pool in the Scheduler process.
        platform_pool.dispose()
        self._factory = platform_pool.QueuePool
        self._patch = patch.object(platform_pool, 'QueuePool', new=self._create)
        self._patch.start()
        return self

    def report(self):
        if self._final is not None:
            return dict(self._final)
        pools = platform_pool._payload()['pools']
        fields = ('limit', 'acquired', 'opened', 'timeouts', 'reconnects', 'in_use', 'waiting', 'idle')
        counts = {key: sum(pool[key] for pool in pools) for key in fields}
        with self._lock:
            counts['peak_in_use'] = self._peak
        return counts

    def __exit__(self, *exc):
        self._patch.stop()
        self._final = self.report()
        for pool in self._pools:
            event.remove(pool, 'checkout', self._checkout)
            event.remove(pool, 'checkin', self._checkin)
        self._pools.clear()
        if not self._final['in_use'] and not self._final['waiting']:
            platform_pool.dispose()
