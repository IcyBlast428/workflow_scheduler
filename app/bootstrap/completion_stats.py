"""Update live statistics in completion order inside the history transaction."""
from app.bootstrap.execution_state import FAILURE_SQL, is_failure

_HISTORY = ('wfs_run_history', 'wfs_run_history_archive')


def already_saved(db, run_id):
    # Archive moves are atomic. Read both tables in one statement so a replay
    # after a lost commit response cannot account for the same execution twice.
    return bool(db.execute_query_sql(
        'SELECT 1 FROM wfs_run_history WHERE id=? UNION ALL '
        'SELECT 1 FROM wfs_run_history_archive WHERE id=? LIMIT 1', params=(run_id, run_id)))


def _later_results(db, pid, ended, run_id):
    # Use the stored timestamp (including database rounding) and the same ID
    # tie-breaker as history pagination. The usual path is two index probes.
    branches = ' UNION ALL '.join(
        f'(SELECT id,end_time FROM {table} WHERE pid=? AND end_time>=? ORDER BY end_time DESC,id DESC LIMIT 1)'
        for table in _HISTORY)
    latest = db.execute_query_sql(f'SELECT id FROM ({branches}) recent ORDER BY end_time DESC,id DESC LIMIT 1',
                                  params=(pid, ended) * 2)
    if latest[0][0] == run_id:
        return None

    # Only an out-of-order result needs the suffix. A newer success makes
    # this insertion irrelevant to both the current streak and notifications.
    suffix = ' UNION ALL '.join(
        f'SELECT id,state,end_time FROM {table} WHERE pid=? AND end_time>=? AND (end_time>? OR id>?)'
        for table in _HISTORY)
    return db.execute_query_sql(
        f'SELECT COUNT(CASE WHEN state=0 THEN 1 END), COUNT(DISTINCT CASE WHEN {FAILURE_SQL} THEN id END), '
        f'MIN(CASE WHEN {FAILURE_SQL} THEN end_time END) FROM ({suffix}) later',
        params=(pid, ended, ended, run_id) * 2)[0]


def apply_result(db, record, ended, output):
    from app.bootstrap.notifications import enqueue_result
    pid, state = record['pid'], record.get('state')
    later = _later_results(db, pid, ended, record['run_id'])
    if later is None:
        if state == 0:
            db.execute_sql('UPDATE wfs_job_stats SET last_status=0,last_sms_alarm=NULL,failed_times=0 WHERE pid=?',
                           params=(pid,))
        elif is_failure(state):
            db.execute_sql('UPDATE wfs_job_stats SET last_status=?,failed_times=failed_times+1 WHERE pid=?',
                           params=(state, pid))
        else:
            db.execute_sql('UPDATE wfs_job_stats SET last_status=? WHERE pid=?', params=(state, pid))
        enqueue_result(db, record, output)
        return
    successes, failures, first_failure = later
    if successes:
        return
    if failures:
        if state == 0:
            # A late success separates two incidents. Keep the later one open.
            db.execute_sql('UPDATE wfs_job_stats SET failed_times=? WHERE pid=?', params=(failures, pid))
            db.execute_sql('UPDATE wfs_alert_incidents SET failures=?,opened_at=? WHERE pid=?',
                           params=(failures, first_failure, pid))
        elif is_failure(state):
            db.execute_sql('UPDATE wfs_job_stats SET failed_times=failed_times+1 WHERE pid=?', params=(pid,))
            db.execute_sql('UPDATE wfs_alert_incidents SET failures=failures+1,'
                           'opened_at=LEAST(opened_at,?) WHERE pid=?', params=(ended, pid))
        return
    if state == 0:
        db.execute_sql('UPDATE wfs_job_stats SET last_sms_alarm=NULL, failed_times=0 WHERE pid=?', params=(pid,))
    elif is_failure(state):
        db.execute_sql('UPDATE wfs_job_stats SET failed_times=failed_times+1 WHERE pid=?', params=(pid,))
    enqueue_result(db, record, output)
