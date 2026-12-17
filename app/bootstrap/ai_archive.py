"""Share completed AI analyses across restarts without storing prompts or API keys.

The caller reauthorizes the source and calculates the content fingerprint before
every lookup. No directory listing or document-by-id endpoint is exposed.
"""
import json
import logging
import os
from pathlib import Path
import re
import stat
import tempfile
import time

from cryptography.fernet import InvalidToken

from app.bootstrap.connection_settings import _cipher
from app.bootstrap.global_vars import DATA_DIR


MAX_RESULTS = 1024
RETENTION = 30 * 86400
MAX_RECORD_BYTES = 192 * 1024
MAX_ARCHIVE_BYTES = 64 * 1024 * 1024
_KEY = re.compile(r'[0-9a-f]{64}')
_LOG = logging.getLogger(__name__)


def _root():
    return Path(os.environ.get('WFS_DATA_DIR', DATA_DIR)) / 'ai-results'


def _path(fingerprint):
    if not isinstance(fingerprint, str) or not _KEY.fullmatch(fingerprint):
        raise ValueError('Invalid AI result fingerprint')
    return _root() / (fingerprint + '.result')


def present(fingerprint):
    """Cheap scheduler scan; API cache hits must pass full load and authorization."""
    path = _path(fingerprint)
    try:
        entry = path.lstat()
        return (stat.S_ISREG(entry.st_mode) and not path.parent.is_symlink()
                and 0 < entry.st_size <= MAX_RECORD_BYTES and entry.st_mtime > time.time() - RETENTION)
    except OSError:
        return False


def load(fingerprint):
    if not present(fingerprint):
        return None
    try:
        with _path(fingerprint).open('rb') as stream:
            data = stream.read(MAX_RECORD_BYTES + 1)
        if len(data) > MAX_RECORD_BYTES:
            return None
        row = json.loads(_cipher('ai-results').decrypt(data, ttl=RETENTION))
        if row.pop('fingerprint') != fingerprint or row['status'] != 'done' or not row['answer']:
            return None
        row.pop('evidence', None)
        if 'previous' in row and time.time() - row['previous'].get('saved_at', 0) >= RETENTION:
            del row['previous']
        return row
    except (OSError, InvalidToken, KeyError, ValueError, TypeError):
        return None


def _prune(root):
    cutoff = time.time() - RETENTION
    rows = []
    for path in root.iterdir():
        # Only files created by this store are ever unlinked.
        if path.suffix not in ('.result', '.tmp') or not _KEY.fullmatch(path.name[:64]):
            continue
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(info.st_mode):
            continue
        if path.suffix == '.tmp':
            if info.st_mtime < time.time() - 86400:
                path.unlink(missing_ok=True)
        elif path.name == path.name[:64] + '.result':
            rows.append((info.st_mtime, path, info.st_size))
    retained = total = 0
    for mtime, path, size in sorted(rows, reverse=True):
        if mtime < cutoff or retained >= MAX_RESULTS or total + size > MAX_ARCHIVE_BYTES:
            path.unlink(missing_ok=True)
        else:
            retained += 1
            total += size


def maintain():
    """Also remove expired ciphertext when no new result is written."""
    root = _root()
    if root.is_dir() and not root.is_symlink():
        _prune(root)


def save(fingerprint, result):
    """Atomic best effort: a full/read-only disk does not fail a successful inference."""
    path = _path(fingerprint)
    temporary = None
    try:
        if result.get('status') != 'done' or not result.get('answer'):
            return False
        row = {key: result[key] for key in ('id', 'status', 'answer', 'model')}
        if result.get('diagnosis'):
            row['diagnosis'] = result['diagnosis']
            if result.get('previous'):
                row['previous'] = result['previous']
        if result.get('review') is not None:
            row['review'] = result['review']
        if result.get('highlights'):
            row['highlights'] = result['highlights']
        if result.get('timing'):
            row['timing'] = result['timing']
        row.update(saved_at=result.get('saved_at') or time.time(), fingerprint=fingerprint)
        data = _cipher('ai-results').encrypt(json.dumps(row, ensure_ascii=False).encode('utf-8'))
        if len(data) > MAX_RECORD_BYTES:
            return False
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if path.parent.is_symlink():
            return False
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=fingerprint + '.', suffix='.tmp',
                                         delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        _prune(path.parent)
        return path.is_file()
    except (OSError, ValueError, KeyError, TypeError) as exc:
        _LOG.warning('AI result archive unavailable (%s)', type(exc).__name__)
        return False
    finally:
        if temporary:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
