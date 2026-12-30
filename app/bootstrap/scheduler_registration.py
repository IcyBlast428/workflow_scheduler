"""Apply one validated task definition without starting any business process."""
import logging

from app.bootstrap.dispatch_spec import TaskInvocation
from app.bootstrap.execution import execute_py
from app.bootstrap.running_state import ignores
from app.bootstrap.schedule_config import build_scheduler_trigger, expired_once, record_application

logger = logging.getLogger(__name__)


def remove_job(scheduler, pid):
    if pid and scheduler.get_job(pid):
        scheduler.remove_job(pid)


def _register(scheduler, spec, version, *, targeted):
    pid = spec['pid']
    try:
        rules = spec.get('schedule_rules')
        trigger = build_scheduler_trigger(spec.get('trigger'), {} if rules is None else rules)
        # DateTrigger may return the same old timestamp after a restart. Never re-arm it.
        if not expired_once(trigger):
            limits = spec.get('schedule_form') or {}
            # ScheduledExecutor uses identity to route execute_py through the durable queue.
            scheduler.add_job(
                func=execute_py,
                trigger=trigger,
                args=TaskInvocation.from_spec(pid, spec).scheduler_args(),
                name=spec.get('task_name') or pid,
                kwargs={'limits': {**limits, '_schedule_revision': version}},
                replace_existing=True,
                max_instances=spec.get('max_instances') or 1,
                coalesce=True,
                id=pid,
                misfire_grace_time=int(limits.get('misfire_grace_seconds', 600)),
            )
            scheduler.resume_job(pid)
        record_application(pid, version, 'applied')
    except Exception as exc:
        logger.warning('failed to register job %s: %s', pid, exc)
        remove_job(scheduler, pid)
        record_application(pid, version, 'failed', str(exc))
        if targeted:
            raise


def apply_schedule(scheduler, spec, *, targeted, action):
    """Apply one schedule. Return whether the task belongs in the statistics update."""
    pid = spec['pid']
    if targeted:
        # An explicit edit must replace even a currently running schedule definition.
        remove_job(scheduler, pid)

    config = spec.get('config_record') or {}
    if spec.get('error'):
        message = 'invalid task config for {}: {}'.format(pid, spec['error'])
        logger.warning(message)
        remove_job(scheduler, pid)
        if config:
            record_application(pid, config.get('version', 1), 'failed', message)
        if targeted:
            raise ValueError(message)
        return False

    version = config.get('version', 0)
    if spec.get('schedule_enabled') and pid in ignores:
        ignores.remove(pid)

    if pid in ignores:
        remove_job(scheduler, pid)
        if spec.get('schedule_configured'):
            record_application(pid, version, 'applied')
    elif spec.get('main_file_error'):
        logger.warning('invalid task entry for %s: %s', pid, spec['main_file_error'])
        remove_job(scheduler, pid)
        record_application(pid, version, 'failed', spec['main_file_error'])
        if targeted:
            raise ValueError('task entry file is invalid for {}: {}'.format(pid, spec['main_file_error']))
    elif not spec.get('schedule_configured'):
        remove_job(scheduler, pid)
        if targeted and action == 'start':
            raise ValueError('task {} has no schedule strategy yet'.format(pid))
    elif not spec.get('start_enabled') and action != 'start':
        remove_job(scheduler, pid)
        record_application(pid, version, 'applied')
    elif scheduler.get_job(pid):
        record_application(pid, version, 'applied')
    else:
        _register(scheduler, spec, version, targeted=targeted)
    return True
