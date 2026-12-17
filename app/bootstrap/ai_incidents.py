"""Bounded fault counters. Only the scheduler's AI service writes these encrypted daily shards."""
from datetime import timedelta
import json
import logging
import os
from pathlib import Path
import tempfile
from threading import RLock

from cryptography.fernet import InvalidToken

from app.bootstrap import ai_archive
from app.bootstrap.connection_settings import _cipher
from app.bootstrap.timebase import business_now, business_time

DAYS = 30
DAILY_LIMIT = 16384
_LOG = logging.getLogger(__name__)
_lock = RLock()
_index = None


class Index:
    def __init__(self, root):
        self.root = root
        self.days = {}
        self.dirty = set()
        self.seen = set()
        self.groups = {}
        self.today = None
        self.rollover()
        if not root.is_dir() or root.is_symlink():
            return
        for path in root.glob('fault-????-??-??.enc'):
            day = path.stem[6:]
            if day < self.cutoff or day > self.today or path.is_symlink():
                continue
            try:
                if path.stat().st_size > 4 * 1024**2:
                    continue
                rows = json.loads(_cipher('ai-faults').decrypt(path.read_bytes()))
                if isinstance(rows, dict):
                    for key, (group, at) in rows.items():
                        self.add(key, group, at, dirty=False)
            except (InvalidToken, OSError, TypeError, ValueError):
                _LOG.warning('Unreadable fault statistics for %s', day)

    def rollover(self):
        now = business_now().date()
        if self.today == now.isoformat():
            return
        self.today = now.isoformat()
        self.cutoff = (now - timedelta(days=DAYS - 1)).isoformat()
        expired = [day for day in self.days if day < self.cutoff]
        if expired:
            retained = [rows for day, rows in self.days.items() if day not in expired]
            self.dirty.difference_update(expired)
            self.days.clear()
            self.seen.clear()
            self.groups.clear()
            for rows in retained:
                for key, (group, at) in rows.items():
                    self.add(key, group, at, dirty=False)
        if self.root.is_dir() and not self.root.is_symlink():
            for path in self.root.glob('fault-????-??-??.enc'):
                if path.stem[6:] < self.cutoff:
                    try:
                        path.unlink(missing_ok=True)
                    except OSError:
                        _LOG.warning('Expired fault statistics cleanup deferred')

    def add(self, key, group, at, dirty=True):
        day = at[:10]
        if key in self.seen or day < self.cutoff or day > self.today:
            return
        events = self.days.setdefault(day, {})
        if len(events) >= DAILY_LIMIT:
            return
        events[key] = (group, at)
        self.seen.add(key)
        stats = self.groups.setdefault(group, dict(occurrences=0, analyses=0))
        if key.startswith('run:'):
            stats['occurrences'] += 1
            stats['first_at'] = min(stats.get('first_at', at), at)
            stats['last_at'] = max(stats.get('last_at', at), at)
        else:
            stats['analyses'] += 1
        if dirty:
            self.dirty.add(day)

    def flush(self):
        if not self.dirty or self.root.is_symlink():
            return
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        for day in list(self.dirty):
            data = _cipher('ai-faults').encrypt(json.dumps(self.days[day], separators=(',', ':')).encode())
            temp = None
            try:
                with tempfile.NamedTemporaryFile(dir=self.root, delete=False) as stream:
                    temp = Path(stream.name)
                    stream.write(data)
                os.replace(temp, self.root / f'fault-{day}.enc')
                self.dirty.remove(day)
            finally:
                if temp:
                    temp.unlink(missing_ok=True)


def _current():
    global _index
    root = ai_archive._root()
    if _index is None or _index.root != root:
        _index = Index(root)
    _index.rollover()
    return _index


def note(group, *, run_id=None, job_id=None, at=None):
    if not group:
        return
    try:
        with _lock:
            key = 'run:' + run_id if run_id else 'job:' + job_id
            index = _current()
            if key not in index.seen:
                when = business_time(at) if at else business_now()
                index.add(key, group, when.isoformat(' ', timespec='seconds'))
    except Exception:
        _LOG.warning('Fault statistics update deferred', exc_info=True)


def flush():
    try:
        with _lock:
            _current().flush()
    except Exception:
        _LOG.warning('Fault statistics persistence deferred', exc_info=True)


def stats(group):
    if not group:
        return None
    try:
        with _lock:
            row = _current().groups.get(group)
            if row and row['occurrences']:
                return dict(fingerprint=group[:10], **row, days=DAYS)
    except Exception:
        _LOG.warning('Fault statistics unavailable', exc_info=True)
