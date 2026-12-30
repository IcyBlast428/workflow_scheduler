"""APScheduler events, including manual handoff failures and skipped firings."""
from apscheduler.events import EVENT_JOB_ERROR, EVENT_JOB_MAX_INSTANCES, EVENT_JOB_MISSED

from app.bootstrap.database import GaussDB
from app.bootstrap.execution import release_reservation
from app.bootstrap.execution_state import MISSED, SKIPPED
from app.bootstrap.global_vars import uuidhex
from app.bootstrap.operations import create_run, now, save_history, update_run
from app.bootstrap.running_state import manual_submissions
from app.bootstrap.task_loader import discover_task_specs
from app.bootstrap.timebase import business_now, business_time
from app.extensions import scheduler

EVENT_MASK = EVENT_JOB_ERROR | EVENT_JOB_MISSED | EVENT_JOB_MAX_INSTANCES


def _warning(event):
    if event.code == EVENT_JOB_MAX_INSTANCES:
        if not event.scheduled_run_times:
            return ''
        return ('Execution of job:{} next run at:{} CST skipped: maximum number of running instances \n'
                r'            reached\n一般是由于运行所需的时间大于周期造成阻塞导致的问题,可以在配置文件中增加最大线程数MAX_INSTANCES'
                ).format(event.job_id, event.scheduled_run_times[0])
    if event.code == EVENT_JOB_MISSED:
        return 'APScheduler EVENT_JOB_MISSED'
    if event.code == EVENT_JOB_ERROR:
        return 'APScheduler EVENT_JOB_ERROR'
    return 'APScheduler报错码:{}'.format(event.code)


def _missed_submission(pending):
    reservation, queued = pending
    release_reservation(reservation)
    record = update_run(queued['run_id'], active_record=queued, status='missed', state=MISSED,
                        exit_cause='launch_timeout', end_time=now(), reason='派发后错过启动窗口，未启动。')
    save_history(record)


def _missed_firings(event, job_name):
    spec = next((item for item in discover_task_specs() if item['pid'] == event.job_id), None)
    if not spec:
        return
    skipped = event.code == EVENT_JOB_MAX_INSTANCES
    times = getattr(event, 'scheduled_run_times', None) or [getattr(event, 'scheduled_run_time', None)]
    for planned in times:
        run_id = create_run(event.job_id, job_name, group_name=spec['group_name'],
                            folder_name=spec['folder_name'], dir_name=spec['dir_name'],
                            scheduled_time=business_time(planned).isoformat(' ') if planned else '')
        record = update_run(run_id, status='skipped' if skipped else 'missed',
                            state=SKIPPED if skipped else MISSED, end_time=now(),
                            reason='此任务的并发名额已满，本次调度跳过。' if skipped else '错过允许的调度窗口，本次未执行。')
        save_history(record)


def my_listener(event):
    # Only the callback that takes the handoff can release its reservation.
    pending = manual_submissions.take(event.job_id)
    if pending is not None:
        _missed_submission(pending)
    job = scheduler.get_job(event.job_id)
    job_name = job.name if job else event.job_id
    warning = _warning(event)
    if pending is None and event.code in (EVENT_JOB_MAX_INSTANCES, EVENT_JOB_MISSED):
        _missed_firings(event, job_name)
    with GaussDB() as db:
        db.execute_sql(sql='INSERT INTO wfs_schedule_history(id,pid,taskname,system_info,datetime_info) '
                           'VALUES (?,?,?,?,?)',
                       params=(uuidhex(), event.job_id, job_name, warning, business_now()))


def ensure_listener_registered():
    # APScheduler ignores a missing callback. Always remove this same function object.
    scheduler.remove_listener(my_listener)
    scheduler.add_listener(my_listener, EVENT_MASK)
