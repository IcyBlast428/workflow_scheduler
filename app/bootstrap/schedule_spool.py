"""Single-scheduler write-ahead files for automatic firings, never for claimed work."""
import hashlib
import json
import logging
import threading
import time

from app.bootstrap import recovery_files
from app.bootstrap.connection_settings import _cipher

_log = logging.getLogger(__name__)
_locks = tuple(threading.Lock() for _ in range(64))
_order = recovery_files.ReplayOrder()
_next_read_warning = 0
_pending_lock = threading.Lock()
_pending = {}
_next_prune = 0


def _track(root, key, pid):
    with _pending_lock:
        _pending[root, key] = pid


def _forget(root, key):
    with _pending_lock:
        _pending.pop((root, key), None)


def index_pending():
    # Rebuild once on scheduler restart. New deferrals are tracked by submit().
    root = directory()
    for key in recovery_files.recovery_ids(root, None):
        with _lock(key):
            try:
                item = _read(root, key)
                _track(root, key, item['args'][1])
            except FileNotFoundError:
                continue
            except Exception:
                _log.error('Cannot index scheduled receipt: %s', key, exc_info=True)


def blocked_tasks():
    global _next_prune
    root = directory()
    with _pending_lock:
        if not _pending:
            return set()
        # Discard receipts removed externally without stat() on every dispatch.
        if time.monotonic() >= _next_prune:
            _next_prune = time.monotonic() + 30
            try:
                present = set(recovery_files.recovery_ids(root, None))
            except OSError:
                pass
            else:
                for folder, key in list(_pending):
                    if folder == root and key not in present:
                        del _pending[folder, key]
        return {pid for (folder, _), pid in _pending.items() if folder == root}


def directory():
    from app.bootstrap.operations import _directory
    return _directory / 'scheduled'


def has_backlog():
    """Ignore receipts still in the normal submission path."""
    root = directory()
    cutoff = time.time() - 10
    try:
        for key in recovery_files.recovery_ids(root, 100):
            try:
                if (root / (key + '.json')).stat().st_mtime < cutoff:
                    return True
            except FileNotFoundError:
                continue
    except OSError:
        return True
    return False


def identifier(item):
    key = item['args'][1] + '|' + item['planned']
    return 'schedule_' + hashlib.sha256(key.encode()).hexdigest()


def _key(item):
    return identifier(item)[-32:]


def _lock(key):
    return _locks[int(key[:2], 16) % len(_locks)]


def _save(root, key, item):
    # The frozen arguments may include task parameters. Authenticate them before replay.
    payload = json.dumps(item, ensure_ascii=False).encode()
    token = _cipher('scheduled:' + key).encrypt(payload).decode()
    recovery_files.write_json(root, key, {'token': token})


def _read(root, key):
    with recovery_files.open_shared_read(root / (key + '.json')) as stream:
        token = json.load(stream)['token']
    item = json.loads(_cipher('scheduled:' + key).decrypt(token.encode()))
    if _key(item) != key:
        raise ValueError('scheduled recovery identity mismatch')
    return item


def _remove(root, key):
    _forget(root, key)
    try:
        (root / (key + '.json')).unlink(missing_ok=True)
    except OSError:
        # A surviving copy is safe: the database checks the full firing ID under lock.
        _log.warning('Scheduled receipt cleanup deferred: %s', key)


def submit(item, persist):
    key = _key(item)
    root = directory()
    with _lock(key):
        saved = False
        existing = False
        try:
            existing = (root / (key + '.json')).exists()
            if existing:
                item = _read(root, key)
            else:
                _save(root, key, item)
            saved = True
        except Exception:
            if existing:
                # Do not replace a previous, unverifiable intent with today's settings.
                _log.exception('Cannot verify existing scheduled receipt: %s', key)
                raise
            # A full disk must not turn a working queue into a missed schedule.
            _log.exception('Scheduled spool unavailable, using direct admission: %s', key)
        try:
            result = persist(item, recovering=existing)
        except Exception:
            if not saved:
                _log.critical('No durable receipt for scheduled firing %s', identifier(item))
                raise
            _track(root, key, item['args'][1])
            # Preserve any resolved parameters and the original expiry across a DB outage.
            if 'window' in item:
                try:
                    _save(root, key, item)
                except Exception:
                    _log.exception('Original scheduled receipt retained: %s', key)
            _log.warning('Scheduled submission deferred: %s', key, exc_info=True)
            return identifier(item)
        if saved:
            _remove(root, key)
        return result


def recover(persist, limit=16):
    """Replay a bounded batch without waiting on a live writer."""
    global _next_read_warning
    root = directory()
    deadline = time.monotonic() + .2
    for key in _order.candidates(root, limit):
        if time.monotonic() >= deadline:
            break
        lock = _lock(key)
        if not lock.acquire(blocking=False):
            continue
        try:
            try:
                item = _read(root, key)
            except FileNotFoundError:
                _forget(root, key)
                continue
            except Exception:
                _order.defer(root, key)
                if time.monotonic() >= _next_read_warning:
                    _log.error('Unreadable scheduled receipt retained: %s', key)
                    _next_read_warning = time.monotonic() + 60
                continue
            try:
                persist(item, recovering=True)
            except Exception:
                _order.defer(root, key)
                _log.warning('Scheduled recovery deferred: %s', key, exc_info=True)
                break
            _remove(root, key)
        finally:
            lock.release()
