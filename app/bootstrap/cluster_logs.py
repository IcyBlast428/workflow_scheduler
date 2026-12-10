"""Read retained Job log pages from their owner and retire orphaned local copies."""
import codecs
import json
import os
from pathlib import Path
import re
import time

import requests

PAGE = 64 * 1024
RUN_ID = re.compile(r'[a-f0-9]{32}')


def page(stream, offset, terminal):
    size = os.fstat(stream.fileno()).st_size if stream else 0
    start = max(0, size - PAGE) if offset == 'tail' else min(size, max(0, int(offset)))
    data = b''
    content = ''
    if stream:
        stream.seek(start)
        data = stream.read(PAGE)
        if start:
            while data and data[0] & 0xc0 == 0x80:
                start += 1
                data = data[1:]
        decoder = codecs.getincrementaldecoder('utf-8')(errors='replace')
        content = decoder.decode(data, final=terminal and stream.tell() >= size)
        pending = decoder.getstate()[0]
        if pending:
            data = data[:-len(pending)]
    end = start + len(data)
    return dict(content=content, start_offset=start, next_offset=end, log_size=size,
                log_unavailable=stream is None, has_more=end < size)


def mark_written(path):
    # Only logs explicitly produced by the Kubernetes observer are owned here.
    marker = path.with_suffix('.log.origin')
    if not marker.is_file():
        marker.touch(exist_ok=True)


def _journal_rows(ids):
    from app.bootstrap import journal, operations
    if not ids:
        return {}
    with journal.connection(operations._directory) as db:
        placeholders = ','.join('?' for _ in ids)
        rows = db.execute(f'SELECT run_id,payload,log_path FROM journal WHERE run_id IN ({placeholders})', tuple(ids))
        return {rid: (json.loads(body), path) for rid, body, path in rows}


def peer_page(replica, day, run_id, offset):
    from app.bootstrap.cluster_artifacts import _safe_file
    from app.bootstrap.operations import TERMINAL
    from app.bootstrap.task_source import SourceError
    if not RUN_ID.fullmatch(run_id) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', day):
        raise SourceError('日志不存在。', 404)
    record, saved = _journal_rows([run_id]).get(run_id, ({}, None))
    relative = f'{day}/{run_id[:2]}/{run_id}.log'
    if (record.get('cluster_log_node') != replica.node or record.get('log_cleaned_at') or
            saved != 'logs/' + relative or not os.environ.get('WFS_NODE_RUN_LOGS')):
        raise SourceError('该执行日志已不可用。', 404)
    with _safe_file(Path(os.environ['WFS_NODE_RUN_LOGS']).resolve(), relative) as stream:
        return page(stream, offset, record['status'] in TERMINAL)


def remote(record, offset):
    from app.bootstrap.cluster_artifacts import Replica
    result = page(None, offset, True)
    if not record.get('log_cleaned_at') and os.getenv('WFS_ARTIFACT_NODE'):
        try:
            replica = Replica.configured()
        except (OSError, ValueError, KeyError):
            return {**result, 'record': record}
        origin = replica.peers.get(record.get('cluster_log_node'))
        day, run_id = record.get('created_at', '')[:10], record['run_id']
        if origin and re.fullmatch(r'\d{4}-\d{2}-\d{2}', day) and RUN_ID.fullmatch(run_id):
            try:
                with requests.get(origin.rstrip('/') + f'/run-logs/{day}/{run_id}', params={'offset': offset},
                                  stream=True, cert=replica.cert, verify=replica.ca, allow_redirects=False,
                                  timeout=(3, 8)) as response:
                    if response.status_code == 200:
                        # One page plus JSON escaping overhead; never materialize a whole remote log.
                        raw = bytearray()
                        for chunk in response.iter_content(PAGE):
                            raw.extend(chunk)
                            if len(raw) > 8 * PAGE:
                                raise ValueError('日志分页响应过大。')
                        data = json.loads(raw)
                        if (set(data) == set(result) and isinstance(data['content'], str) and
                                all(type(data[k]) is int for k in ('start_offset', 'next_offset', 'log_size')) and
                                0 <= data['start_offset'] <= data['next_offset'] <= data['log_size'] and
                                data['next_offset'] - data['start_offset'] <= PAGE and
                                all(type(data[k]) is bool for k in ('log_unavailable', 'has_more'))):
                            result = data
            except (requests.RequestException, ValueError, KeyError, TypeError):
                pass
    return {**result, 'record': record}


def sweep_markers(logs):
    """Yield bounded sweep batches; preserve the old automatic retention window."""
    logs = Path(logs)
    batch = []
    for marker in logs.glob('*/*/*.log.origin'):
        run_id = marker.name.split('.')[0]
        if marker.is_symlink() or not RUN_ID.fullmatch(run_id):
            continue
        batch.append((run_id, marker))
        if len(batch) == 64:
            _sweep(batch, logs)
            batch = []
            yield
    if batch:
        _sweep(batch, logs)
        yield


def _sweep(batch, root):
    rows = _journal_rows([rid for rid, _ in batch])
    cutoff = time.time() - 86400 * max(60, int(os.getenv('WFS_LOG_RETENTION_DAYS', '90')))
    for rid, marker in batch:
        record, path = rows.get(rid, ({}, None))
        try:
            if not record.get('log_cleaned_at') and (path or marker.stat().st_mtime >= cutoff):
                continue
            relative = marker.relative_to(root)
            if (len(relative.parts) != 3 or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', relative.parts[0]) or
                    relative.parts[1:] != (rid[:2], rid + '.log.origin') or marker.resolve() != root.resolve() / relative):
                continue
            marker.with_suffix('').unlink(missing_ok=True)
            marker.unlink(missing_ok=True)
        except FileNotFoundError:
            pass
