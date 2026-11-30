"""Resolve uncertain dispatches using existing evidence, without submitting work."""
import datetime as dt
import json
import re
import uuid

from app.bootstrap import admission
from app.bootstrap.operations import read_run
from app.bootstrap.timebase import business_now


def _matches(run, pid, actor, identifier):
    return (run.get('pid'), run.get('actor'), run.get('request_id')) == (pid, actor, identifier)


def _find_run(identifier, pid, actor, created, expires, receipt, supplied):
    # Restrict index reads to this task and its dispatch window. An older run
    # outside that window can still be checked directly by its execution ID.
    start = dt.datetime.fromisoformat(created).replace(microsecond=0)
    end = dt.datetime.fromisoformat(expires) if expires else start + dt.timedelta(days=1)
    with admission.store() as db:
        rows = db.execute(
            'SELECT payload FROM wfs_executions WHERE pid=? AND created_at>=? AND created_at<=? '
            'AND POSITION(? IN payload)>0 ORDER BY created_at LIMIT 16',
            (pid, start, end + dt.timedelta(minutes=1), identifier),
        ).fetchall()
    found = set()
    for (raw,) in rows:
        run = json.loads(raw)
        if _matches(run, pid, actor, identifier):
            found.add(run['run_id'])
    if len(rows) == 16 or len(found) > 1:
        return None, '匹配记录不唯一，请核实业务结果并填写处理说明。'
    if receipt and receipt[0] != pid:
        return None, '回执与请求的任务不一致，请人工核对。'
    receipt_run = receipt[2] if receipt else None
    for run_id in {supplied, receipt_run} - {None, ''}:
        try:
            record = read_run(run_id)
        except ValueError:
            return None, '执行编号对应的记录不可用。'
        if not _matches(record, pid, actor, identifier):
            return None, '执行记录与请求编号、任务或发起人不匹配。'
        found.add(run_id)
    if len(found) == 1:
        return found.pop(), '已核对请求与执行记录。'
    return None, '尚未找到唯一匹配的执行记录。'


def reconcile(identifier, operator, action='check', note='', run_id=''):
    if not isinstance(identifier, str) or not 1 <= len(identifier) <= 100:
        raise ValueError('请求编号无效。')
    if action not in ('check', 'close'):
        raise ValueError('核对操作无效。')
    if not isinstance(run_id, str) or (run_id and not re.fullmatch('[a-f0-9]{32}', run_id)):
        raise ValueError('执行编号应为 32 位小写十六进制字符。')
    if not isinstance(note, str) or len(note) > 500 or (action == 'close' and not note.strip()):
        raise ValueError('人工结案需要填写处理说明，最多 500 字。')
    with admission.store() as db:
        row = db.execute('SELECT status,pid,payload,created_at,expires_at,run_id,message,kind FROM work_requests WHERE id=?',
                         (identifier,)).fetchone()
        if not row:
            raise ValueError('请求不存在。')
        status, pid, payload, created, expires, linked, message, kind = row
        if status in ('accepted', 'reviewed'):
            return dict(status=status, run_id=linked, message=message)
        if status != 'unknown':
            raise RuntimeError('仅可核对状态待确认的请求。')
        context = json.loads(payload)
        actor = context['actor']
        # Only direct rows have a server-authored payload and separate tracking ID.
        key = context['request_id'] if kind == 'direct' else identifier
        receipt = db.execute('SELECT pid,status,run_id FROM receipts WHERE actor=? AND key=?',
                             (actor, key)).fetchone()
    if action == 'check':
        linked, message = _find_run(key, pid, actor, created, None if kind == 'direct' else expires, receipt, run_id)
        if not linked:
            return dict(status='unknown', run_id=None, message=message)
        status = 'accepted'
    else:
        status, linked, message = 'reviewed', None, note.strip()
    timestamp = business_now()
    summary = f'{operator} · {timestamp:%Y-%m-%d %H:%M:%S} · {message}'
    with admission.store() as db:
        db.execute('BEGIN')
        current = db.execute('SELECT status,run_id,message FROM work_requests WHERE id=?', (identifier,)).fetchone()
        if current and current[0] in ('accepted', 'reviewed'):
            return dict(status=current[0], run_id=current[1], message=current[2])
        if not current or current[0] != 'unknown':
            raise RuntimeError('请求状态已变化，请刷新。')
        current_receipt = db.execute('SELECT pid,status,run_id FROM receipts WHERE actor=? AND key=?',
                                     (actor, key)).fetchone()
        if current_receipt != receipt:
            raise RuntimeError('执行回执在核对期间已更新，请重新核对。')
        # The namespace lock protects the re-read through commit, including
        # ODBC drivers that do not report UPDATE row counts.
        db.execute('UPDATE work_requests SET status=?,run_id=?,message=? WHERE id=?', (status, linked, summary, identifier))
        if receipt and receipt[0] == pid and linked:
            db.execute("UPDATE receipts SET status='accepted',run_id=?,message=? WHERE actor=? AND key=? "
                       "AND pid=? AND status IN ('pending','unknown')", (linked, message, actor, key, pid))
        if not receipt:
            # Preserve deduplication even after this terminal queue row expires.
            db.execute('INSERT INTO receipts(actor,key,pid,status,run_id,message,created_at) VALUES(?,?,?,?,?,?,?)',
                       (actor, key, pid, 'accepted' if linked else 'unknown', linked, summary, str(timestamp)))
        db.execute('INSERT INTO wfs_audit(id,actor,action,target,outcome,details,created_at) VALUES(?,?,?,?,?,?,?)',
                   (uuid.uuid4().hex, operator, 'dispatch_reconcile', identifier, 'success',
                    json.dumps(dict(status=status, pid=pid, request_id=key, run_id=linked, note=message), ensure_ascii=False), timestamp))
    return dict(status=status, run_id=linked, message=summary)
