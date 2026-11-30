"""Bounded inference observations shared by the single scheduler writer and admin Web workers."""
from collections import defaultdict
import json
import logging
import os
from pathlib import Path
import tempfile
from threading import Lock

from app.bootstrap.global_vars import DATA_DIR


SAMPLE_LIMIT = 256
_LOCK = Lock()


def _path():
    return Path(os.environ.get('WFS_DATA_DIR', DATA_DIR)) / 'ai-metrics.json'


def _read():
    path = _path()
    try:
        if not path.is_symlink() and path.stat().st_size <= 512 * 1024:
            rows = json.loads(path.read_text(encoding='utf8'))
            if isinstance(rows, list):
                return rows[-SAMPLE_LIMIT:]
    except (OSError, ValueError, UnicodeError):
        pass
    return []


def record(profile_key, kind, success, timing, coverage):
    # No identifiers for the task, account or job. A cache hit never enters this path.
    row = dict(profile=profile_key[0], model=profile_key[1], kind=kind, success=success,
               queue_ms=timing['queue_ms'], total_ms=timing['total_ms'],
               reviewed=coverage.get('files_reviewed', 0), total=coverage.get('files_total', 0))
    path = _path()
    temporary = None
    try:
        with _LOCK:
            rows = [*_read(), row][-SAMPLE_LIMIT:]
            path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf8', dir=path.parent, delete=False) as stream:
                temporary = Path(stream.name)
                json.dump(rows, stream, ensure_ascii=False, separators=(',', ':'))
            os.replace(temporary, path)
    except OSError as exc:
        logging.getLogger(__name__).warning('AI timing metrics unavailable (%s)', type(exc).__name__)
    finally:
        if temporary:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def summary():
    groups = defaultdict(list)
    for row in _read():
        if (isinstance(row, dict) and all(isinstance(row.get(k), str) for k in ('profile', 'model', 'kind'))
                and type(row.get('success')) is bool
                and all(type(row.get(k)) is int and row[k] >= 0 for k in ('queue_ms', 'total_ms', 'reviewed', 'total'))):
            groups[row['profile'], row['model'], row['kind']].append(row)
    result = []
    for (profile, model, kind), samples in sorted(groups.items()):
        done = [r for r in samples if r['success']]
        total = sum(r['total'] for r in done)
        result.append(dict(profile=profile, model=model, kind=kind, completed=len(done), failed=len(samples)-len(done),
                           queue_ms=round(sum(r['queue_ms'] for r in done)/len(done)) if done else None,
                           total_ms=round(sum(r['total_ms'] for r in done)/len(done)) if done else None,
                           coverage_pct=round(100 * sum(r['reviewed'] for r in done)/total, 1) if total else None))
    return dict(limit=SAMPLE_LIMIT, groups=result)
