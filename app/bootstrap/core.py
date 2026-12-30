"""Stable scheduler entry points and ownership transfer for an admitted run."""
import datetime
import logging

from app.bootstrap import operations, schedule_sync
from app.bootstrap.coordination import configuration_lock as _configuration_lock, serialized_configuration
from app.bootstrap.execution import execute_py, kill_process, release_reservation
from app.bootstrap.global_vars import TASK_DIR, uuidhex
from app.bootstrap.invocation_resolver import release_invocation, resolve_invocation, scheduled_invocation
from app.bootstrap.notification_recipients import getReceiverList  # existing external imports
from app.bootstrap.operations import create_run, mark_ready, now, update_run
from app.bootstrap.running_state import ignores, manual_submissions, runnings
from app.bootstrap.scheduler_events import my_listener  # preserve callback identity for callers
from app.bootstrap.timebase import business_now
from app.extensions import scheduler
from app.shared.errors import CapacityUnavailable

logger = logging.getLogger(__name__)


def execute_manual(*args, manual_job_id, run_id=None, limits=None, scheduled_time=None):
    pending = manual_submissions.take(manual_job_id)
    if pending is None:
        # A missed-job callback or an earlier invocation already took ownership.
        return
    _, queued = pending
    return execute_py(*args, run_id=run_id, limits=limits, scheduled_time=scheduled_time, queued_record=queued)


def abort_manual_submission(job_id):
    """Release a failed handoff only if execute_manual has not taken ownership."""
    pending = manual_submissions.take(job_id)
    if pending is not None:
        reservation, queued = pending
        release_reservation(reservation)
        update_run(queued['run_id'], active_record=queued, status='interrupted', state=-1,
                   end_time=now(), reason='Could not enqueue execution.')


@serialized_configuration
def call_task_once(pid, actor='admin', context=None):
    """校验请求，预留名额并记账，最后将执行权交给调度器。"""
    from app.bootstrap import admission, operational_policy

    admission.ensure_open()
    context = context or {}
    resolved = resolve_invocation(pid, context)
    task, policy = resolved.task, resolved.policy
    manual_job_id = 'manual_{}_{}'.format(pid, uuidhex())
    limit = task.max_instances
    if context.get('source') in ('scheduled', 'retry') or context.get('downtime'):
        from app.bootstrap.failure_guard import automatic_limit
        limit = automatic_limit(pid, policy, limit)
    long_task = policy.get('long_task', False)
    reservation = runnings.claim(pid, limit, task.group_name, long_task=long_task)
    if reservation is None:
        raise CapacityUnavailable(runnings.capacity_reason(pid, limit, task.group_name, long_task=long_task))

    # A queued request keeps its original deadline. Only a direct submission needs a new one.
    try:
        expires = context.get('expires_at')
        if not expires:
            expires = str(business_now() + datetime.timedelta(
                seconds=operational_policy.load('dispatch')['max_wait_seconds']))
        queued = create_run(pid, task.task_name or task.folder_name, actor=actor, queue_expires_at=expires,
                            return_record=True, **resolved.run_fields)
        run_id = queued['run_id']
    except Exception:
        release_reservation(reservation)
        raise

    manual_submissions.hold(manual_job_id, reservation, queued)
    try:
        scheduler.add_job(
            func=execute_manual,
            trigger='date',
            run_date=business_now(),
            args=[*task.scheduler_args(), reservation],
            id=manual_job_id,
            kwargs={'manual_job_id': manual_job_id, 'run_id': run_id, 'limits': resolved.limits},
            name='Manual run: {}'.format(task.task_name or pid),
            replace_existing=False,
            max_instances=1,
            misfire_grace_time=60,
        )
    except Exception:
        abort_manual_submission(manual_job_id)
        raise
    return run_id


def start_operations():
    """Only the scheduler service binds configuration retries to periodic maintenance."""
    operations.start_operations(reconcile=schedule_sync.reconcile_configuration)


@serialized_configuration
def aps_start(task_pid=None, action='refresh'):
    """APScheduler bootstrap and public entry point for targeted configuration changes."""
    if task_pid is None:
        # Obtain the exclusive lease and finish crash recovery before registering jobs.
        start_operations()
        from app.bootstrap.system_metrics import cpu_monitor_snapshot
        cpu_monitor_snapshot()

    logger.info('begin to run aps_start pid=%s action=%s', task_pid, action)
    schedule_sync.sync_schedules(task_pid, action, task_root=TASK_DIR)
    if task_pid is None:
        # A failed initial registration must not start maintenance or downtime replay.
        mark_ready()
        from app.bootstrap.runtime_snapshot import start
        start()
    logger.info('end to run aps_start pid=%s action=%s', task_pid, action)
