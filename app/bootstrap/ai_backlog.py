"""Bounded restart recovery for the singleton's automatic failure diagnostics."""
import json
import logging
import os
from pathlib import Path
import tempfile
import time

from cryptography.fernet import InvalidToken

from app.bootstrap import ai_archive, ai_evidence
from app.bootstrap.connection_settings import _cipher

LIMIT = 256
RETENTION = 7 * 86400
_MAX_BYTES = 256 * 1024
_LOG = logging.getLogger(__name__)


class FailureBacklog:
    """Keep only execution references, never logs, source, arguments or prompts."""

    def __init__(self):
        self.path = ai_archive._root() / 'failure-queue.enc'
        self.entries = {}
        try:
            if self.path.parent.is_symlink() or self.path.is_symlink() or not self.path.is_file():
                return
            with self.path.open('rb') as stream:
                raw = stream.read(_MAX_BYTES + 1)
            if len(raw) > _MAX_BYTES:
                return
            for pid, run, created, retry in json.loads(_cipher('ai-backlog').decrypt(raw)):
                if (ai_evidence._PID.fullmatch(pid) and ai_evidence._ID.fullmatch(run)
                        and time.time() - RETENTION < created <= time.time()):
                    self.entries[pid, run, 'failure'] = (created, min(retry, time.time() + 1800))
        except (OSError, InvalidToken, TypeError, ValueError):
            _LOG.warning('AI diagnosis backlog unavailable, rebuilding from recent executions')

    def merge(self, keys, *, discard=()):
        now = time.time()
        previous = self.entries.copy()
        for key in discard:
            self.entries.pop(key, None)
        for key in keys:
            self.entries.setdefault(key, (now, 0))
        fresh = [(key, state) for key, state in self.entries.items() if state[0] > now - RETENTION]
        self.entries = dict(fresh[-LIMIT:])
        if self.entries != previous:
            self._save()
        return [key for key, (_, retry) in self.entries.items() if retry <= now]

    def finish(self, key, delay=0):
        if key not in self.entries:
            return
        if delay:
            self.entries[key] = (self.entries[key][0], time.time() + delay)
        else:
            del self.entries[key]
        self._save()

    def _save(self):
        tmp = None
        try:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            if self.path.parent.is_symlink():
                return
            entries = [[pid, run, *state] for (pid, run, _), state in self.entries.items()]
            data = _cipher('ai-backlog').encrypt(json.dumps(entries).encode())
            with tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False) as stream:
                tmp = Path(stream.name)
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp, self.path)
        except (ValueError, OSError):
            _LOG.warning('AI diagnosis backlog write deferred')
        finally:
            if tmp:
                try:
                    tmp.unlink(missing_ok=True)
                except OSError:
                    pass
