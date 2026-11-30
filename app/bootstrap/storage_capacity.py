"""Hourly low-priority capacity sampling; HTTP requests only read saved samples."""
import datetime as dt
import json
import logging
import os
from pathlib import Path
import shutil
import stat
import threading
import time

from app.bootstrap.auxiliary_store import gauss_store
from app.bootstrap.global_vars import DATA_DIR
from app.bootstrap.timebase import business_now

logger = logging.getLogger(__name__)
KEY = 'storage:usage:v1'
TABLES = {'wfs_run_history': 'online', 'wfs_run_history_archive': 'archive',
          'wfs_executions': 'executions', 'wfs_state_journal_journal': 'journal',
          'wfs_state_admission_receipts': 'receipts', 'wfs_state_admission_settings': 'settings'}
RESOURCES = (*TABLES.values(), 'logs', 'outputs')
_lock = threading.Lock()
_next_check = 0.0
_ongoing_scans = {}  # Only the scheduler worker accesses these two bounded iterators.


def _record(size=None, state='unavailable'):
    return {'bytes': size, 'state': state}


def _tables():
    from app.bootstrap.database import GaussDB
    result = {key: _record() for key in TABLES.values()}
    try:
        with GaussDB() as db:
            rows = db.execute_query_sql(
                'SELECT c.relname,pg_total_relation_size(c.oid) FROM pg_class c '
                'JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname=current_schema() '
                'AND c.relname IN (' + ','.join('?' for _ in TABLES) + ')', params=tuple(TABLES))
        for name, size in rows:
            if name in TABLES and size is not None:
                result[TABLES[name]] = _record(int(size), 'measured')
    except Exception:
        logger.warning('Database table capacity unavailable', exc_info=True)
    return result


def _file_sizes(root, outputs):
    """Yield one logical size per entry. Iterators hold at most one directory per depth."""
    use_fd = os.scandir in os.supports_fd and os.open in os.supports_dir_fd

    def walk(path, level, parent=None):
        fd = None
        try:
            if use_fd:
                fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
            with os.scandir(fd if use_fd else path) as entries:
                for entry in entries:
                    try:
                        if entry.is_symlink() or (hasattr(entry, 'is_junction') and entry.is_junction()):
                            yield 0
                        elif entry.is_dir(follow_symlinks=False):
                            if level >= 64:
                                yield None
                                continue
                            yield 0
                            # task-data/<task>/runs/<run>/... also exists for trial-data.
                            if not outputs or level != 1 or entry.name == 'runs':
                                yield from walk(entry.name if use_fd else entry.path, level + 1, fd)
                        elif (outputs and level >= 3) or (not outputs and entry.name.endswith('.log')):
                            info = entry.stat(follow_symlinks=False)
                            yield info.st_size if stat.S_ISREG(info.st_mode) else 0
                        else:
                            yield 0
                    except FileNotFoundError:
                        yield 0
                    except OSError:
                        yield None
        except FileNotFoundError:
            pass  # Rotation between slices is normal for this estimate.
        except OSError:
            yield None
        finally:
            if fd is not None:
                os.close(fd)

    for name in (('task-data', 'trial-data') if outputs else ('executions',)):
        directory = root / name
        if directory.is_symlink() or (hasattr(directory, 'is_junction') and directory.is_junction()):
            yield None
        else:
            yield from walk(directory, 0)


class _Scan:
    def __init__(self, stream):
        self.stream = stream
        self.total = 0
        self.partial = False

    def advance(self, budget, entry_limit):
        deadline = time.monotonic() + budget
        for n in range(entry_limit):
            if time.monotonic() >= deadline:
                break
            try:
                size = next(self.stream)
            except StopIteration:
                return _record(self.total, 'partial' if self.partial else 'estimate'), True
            if size is None:
                self.partial = True
            else:
                self.total += size
            if n % 128 == 127:
                time.sleep(0.015)
        return {**_record(self.total, 'partial'), 'scanning': True}, False


def _files(root, outputs=False, budget=120, ongoing=None, entry_limit=1000000):
    key = (root, outputs)
    pending = ongoing if ongoing is not None else {}
    if not root.is_dir():
        previous = pending.pop(key, None)
        if previous:
            previous.stream.close()
        return _record()
    if key not in pending:
        pending[key] = _Scan(_file_sizes(root, outputs))
    scan = pending[key]
    finished = True
    try:
        result, finished = scan.advance(budget, entry_limit)
        return result
    finally:
        if finished or ongoing is None:
            pending.pop(key)
            scan.stream.close()


def collect(root, ongoing=None):
    resources = _tables()
    resources['logs'] = _files(root, ongoing=ongoing)
    resources['outputs'] = _files(root, outputs=True, ongoing=ongoing)
    disk = None
    try:
        usage = shutil.disk_usage(root)
        disk = dict(free=usage.free, total=usage.total, device=root.stat().st_dev)
    except OSError:
        logger.warning('Data volume capacity unavailable')
    return dict(at=business_now().isoformat(timespec='seconds'), resources=resources, disk=disk)


def read():
    with gauss_store('admission') as db:
        row = db.execute('SELECT payload FROM settings WHERE key=?', (KEY,)).fetchone()
    return json.loads(row[0]) if row else []


def retain(samples, current):
    # One sample per business day for 30 days, updating today's observation hourly.
    day = dt.date.fromisoformat(current['at'][:10])
    if samples and samples[-1]['at'][:10] == current['at'][:10]:
        previous = samples[-1]
        fallback = {}
        for key, item in current['resources'].items():
            if item['state'] in ('measured', 'estimate'):
                continue
            old = previous['resources'].get(key, {})
            if old.get('state') in ('measured', 'estimate'):
                fallback[key] = {**old, 'at': previous['at']}
            elif key in previous.get('last_complete', {}):
                fallback[key] = previous['last_complete'][key]
        if fallback:
            current = {**current, 'last_complete': fallback}
    return [s for s in samples if 0 < (day - dt.date.fromisoformat(s['at'][:10])).days < 30] + [current]


def summarize(samples):
    latest = samples[-1] if samples else {}
    history = []
    if latest:
        now = dt.datetime.fromisoformat(latest['at'])
        history = [(s, (now - dt.datetime.fromisoformat(s['at'])).total_seconds() / 86400)
                   for s in samples[:-1]]
    resources = {}
    for key in RESOURCES:
        item = latest.get('resources', {}).get(key, _record(None, 'pending'))
        rate = None
        if item['state'] in ('measured', 'estimate'):
            for old, _ in history:
                previous = old['resources'].get(key, {})
                if previous.get('state') != item['state']:
                    previous = old.get('last_complete', {}).get(key, {})
                days = (now - dt.datetime.fromisoformat(previous.get('at', old['at']))).total_seconds() / 86400
                if days >= 1 and previous.get('state') == item['state']:
                    rate = round((item['bytes'] - previous['bytes']) / days)
                    break
        resources[key] = {**item, 'bytes_per_day': rate, 'in_30_days':
                          max(0, item['bytes'] + rate * 30) if rate is not None else None}
    disk = latest.get('disk')
    remaining = None
    trend = 'pending' if not latest else 'unavailable' if not disk else 'insufficient'
    if disk:
        for old, days in history:
            last = old.get('disk') or {}
            if days < 1 or (last.get('device'), last.get('total')) != (disk['device'], disk['total']):
                continue
            consumed = last['free'] - disk['free']
            trend = 'growing' if consumed > 0 else 'stable'
            if consumed > 0:
                remaining = round(disk['free'] * days / consumed, 1)
            break
    return dict(sampled_at=latest.get('at'), resources=resources, volume=dict(
        free=disk['free'] if disk else None, days_remaining=remaining, trend=trend))


def _sample():
    global _next_check
    try:
        samples = read()
        if samples:
            age = (business_now() - dt.datetime.fromisoformat(samples[-1]['at'])).total_seconds()
            if 0 <= age < 3600:
                _next_check = time.monotonic() + 3600 - age
                return
        current = collect(Path(DATA_DIR), _ongoing_scans)
        with gauss_store('admission') as db:
            db.replace('settings', ('key', 'payload'), (KEY, json.dumps(retain(samples, current))))
        _next_check = time.monotonic() + 3600
    except Exception:
        logger.exception('Storage capacity sample failed')
        _next_check = time.monotonic() + 300
    finally:
        _lock.release()


def schedule():
    if time.monotonic() >= _next_check and _lock.acquire(blocking=False):
        try:
            threading.Thread(target=_sample, name='wfs-storage-capacity', daemon=True).start()
        except BaseException:
            _lock.release()
            raise
