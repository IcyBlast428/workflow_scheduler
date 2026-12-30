"""Task identities, immutable version references and activation receipts in the platform DB.

Task pointer writes serialize across processes. No writer calls the scheduler or holds a
connection while invalidating a catalog built by a concurrent reader.
"""
import json

from app.bootstrap.database import GaussDB
from app.bootstrap.release_files import VERSION, release_dir
from app.bootstrap.task_cache import invalidate_task_cache
from app.shared.errors import PackageError


def _record(revision, payload):
    return {**json.loads(payload), 'revision': int(revision)}


def registry():
    with GaussDB() as db:
        return _registry(db)


def _registry(db):
    rows = db.execute_query_sql('SELECT pid,revision,payload FROM wfs_package_tasks', return_json=True)
    return {row['pid']: _record(row['revision'], row['payload']) for row in rows}


def task(pid):
    with GaussDB() as db:
        rows = db.execute_query_sql('SELECT revision,payload FROM wfs_package_tasks WHERE pid=?',
                                    params=(pid,), return_json=True)
    if not rows:
        raise PackageError('任务尚未纳入版本管理。', 404)
    return _record(rows[0]['revision'], rows[0]['payload'])


def release(pid, version):
    release_dir(pid, version)
    with GaussDB() as db:
        rows = db.execute_query_sql('SELECT payload FROM wfs_task_releases WHERE pid=? AND version=?', params=(pid, version))
    if not rows:
        raise PackageError('版本不存在。', 404)
    return json.loads(rows[0][0])


def release_records(pairs):
    if not pairs:
        return {}
    with GaussDB() as db:
        return _release_records(db, pairs)


def _release_records(db, pairs):
    releases = {}
    for offset in range(0, len(pairs), 100):
        batch = pairs[offset:offset + 100]
        where = ' OR '.join('(pid=? AND version=?)' for _ in batch)
        params = tuple(value for pair in batch for value in pair)
        rows = db.execute_query_sql('SELECT pid,version,payload FROM wfs_task_releases WHERE ' + where, params=params)
        releases.update({(pid, version): json.loads(payload) for pid, version, payload in rows})
    return releases


def active_releases(db):
    """Share the caller's connection with the schedule/configuration read."""
    active = {pid: r for pid, r in _registry(db).items() if r.get('active_version') and not r.get('deleted_at')}
    versions = _release_records(db, [(pid, r['active_version']) for pid, r in active.items()])
    return active, versions


def versions_for_task(pid):
    with GaussDB() as db:
        rows = db.execute_query_sql('SELECT payload FROM wfs_task_releases WHERE pid=?', params=(pid,))
    for payload, in rows:
        yield json.loads(payload)


def discard_candidate(pid, version):
    """Remove a just-created version if registration of its owner failed."""
    with GaussDB() as db:
        db.execute_sql('DELETE FROM wfs_task_releases WHERE pid=? AND version=?', params=(pid, version))


def _update_release(db, record):
    db.execute_sql('UPDATE wfs_task_releases SET payload=? WHERE pid=? AND version=?',
                   params=(json.dumps(record, ensure_ascii=False), record['pid'], record['version']))


def write_release(record, insert=False):
    with GaussDB() as db:
        if insert:
            db.execute_sql('INSERT INTO wfs_task_releases(pid,version,created_at,payload) VALUES(?,?,?,?)',
                           params=(record['pid'], record['version'], record['created_at'],
                                   json.dumps(record, ensure_ascii=False)))
        else:
            _update_release(db, record)
    return record


def _write_locked(db, record, expected, outcome):
    pid = record['pid']
    db.execute_sql('LOCK TABLE wfs_package_tasks IN EXCLUSIVE MODE')
    rows = db.execute_query_sql('SELECT revision,payload FROM wfs_package_tasks WHERE pid=?', params=(pid,))
    revision = int(rows[0][0]) if rows else 0
    if expected is not None and revision != expected:
        raise PackageError('任务版本已发生变化，请刷新后重新预览。', 409)
    current = json.loads(rows[0][1]) if rows else {}
    data = {**record, 'revision': revision + 1}
    # Descriptions have their own revision and may have been edited after the intent was written.
    if current.get('task_description'):
        data['task_description'] = current['task_description']
    if outcome is not None:
        intent = current.get('pending') or {}
        previous = intent.get('previous') or {}
        if (outcome['pid'] != pid or previous.get('pid') != pid or intent.get('version') != outcome['version']
                or data.get('active_version') not in (previous.get('active_version'), outcome['version'])
                or current.get('active_version') != outcome['version'] or data.get('pending')):
            raise PackageError('发布意图已变化，请刷新后核对。', 409)
        # ODBC rowcount may be unavailable. Never confirm an activation without its release.
        if not db.execute_query_sql('SELECT version FROM wfs_task_releases WHERE pid=? AND version=? FOR UPDATE',
                                    params=(pid, outcome['version'])):
            raise PackageError('版本不存在。', 404)
        _update_release(db, outcome)
    payload = json.dumps(data, ensure_ascii=False)
    if rows:
        db.execute_sql('UPDATE wfs_package_tasks SET revision=?,payload=? WHERE pid=?',
                       params=(data['revision'], payload, pid))
    else:
        db.execute_sql('INSERT INTO wfs_package_tasks(pid,revision,payload) VALUES(?,?,?)',
                       params=(pid, data['revision'], payload))
    return data


def _save(record, expected, outcome=None):
    try:
        with GaussDB() as db:
            db.begin_transaction()
            try:
                data = _write_locked(db, record, expected, outcome)
                db.set_commit()
            except Exception:
                db.set_rollback()
                raise
        return data
    finally:
        # An interrupted commit may have succeeded. Drop any cached intent or old pointer
        # only after releasing the connection, including when the result is uncertain.
        invalidate_task_cache()


def write_task(record, expected=None):
    return _save(record, expected)


def finish_activation(record, outcome, *, expected):
    """Clear exactly one pending intent and write its version outcome in the same transaction."""
    return _save(record, expected, outcome)


def overview(pid=None, *, before=None):
    if before and (not pid or not VERSION.fullmatch(before)):
        raise PackageError('无效的版本分页标识。')
    query = """SELECT t.revision, t.payload, c.task_name
               FROM wfs_package_tasks t LEFT JOIN wfs_task_config c ON c.pid=t.pid"""
    with GaussDB() as db:
        rows = db.execute_query_sql(query + (' WHERE t.pid=?' if pid else ''), params=(pid,) if pid else None)
        tasks = []
        for revision, payload, configured_name in rows:
            record = _record(revision, payload)
            record['task_name'] = configured_name or record['task_name']
            tasks.append(record)
        if not pid:
            return {'tasks': tasks}
        if not tasks:
            raise PackageError('任务尚未纳入版本管理。', 404)
        # The immutable version is the cursor. Resolve its timestamp on the server
        # so ties and the database's timestamp precision survive the round trip.
        sql = 'SELECT payload FROM wfs_task_releases WHERE pid=?'
        params = (pid,)
        if before:
            anchor = db.execute_query_sql('SELECT created_at FROM wfs_task_releases WHERE pid=? AND version=?',
                                          params=(pid, before))
            if not anchor:
                raise PackageError('分页起点已失效，请刷新版本列表。', 409)
            created = anchor[0][0]
            sql += ' AND (created_at < ? OR (created_at = ? AND version < ?))'
            params += (created, created, before)
        rows = db.execute_query_sql(sql + ' ORDER BY created_at DESC, version DESC LIMIT 51', params=params)
    versions = [json.loads(row[0]) for row in rows[:50]]
    for data in versions:
        data['file_count'] = len(data.pop('manifest', []))
    return {'task': tasks[0], 'versions': versions,
            'next_cursor': versions[-1]['version'] if len(rows) > 50 else None}
