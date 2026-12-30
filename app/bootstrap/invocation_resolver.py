"""Resolve an accepted request into a launch and journal fields, without claiming a slot."""
from dataclasses import dataclass
import hashlib
from pathlib import Path

from app.bootstrap import admission, operational_policy, task_loader
from app.bootstrap.dispatch_spec import TaskInvocation, scheduled_fields
from app.bootstrap.running_state import ignores
from app.shared.errors import PlanCancelled


@dataclass(frozen=True)
class ResolvedInvocation:
    task: TaskInvocation
    limits: dict
    policy: dict
    run_fields: dict


def verify_downtime(spec, info, policy):
    if (not spec or spec['pid'] in ignores or not spec.get('start_enabled') or not policy['idempotent']
            or policy['revision'] != info['policy_revision'] or policy['missed_policy'] != info['downtime']
            or (spec.get('config_record') or {}).get('version') != info['schedule_revision']
            or (info.get('entry') and spec.get('main_file') != info['entry'])
            or spec.get('task_release') != info['version']):
        raise PlanCancelled('停机补跑的任务、版本或运行策略已改变，已取消。')


def scheduled_invocation(pid, spec, context):
    """Check the current plan before using the invocation frozen at trigger time."""
    if pid in ignores or not spec.get('schedule_enabled'):
        raise PlanCancelled('任务调度已停用，待执行计划已取消。')
    if (spec.get('config_record') or {}).get('version', 0) != context.get('schedule_revision', 0):
        raise PlanCancelled('调度配置已改变，旧计划不再执行。')
    return {**spec, **scheduled_fields(pid, context), 'schedule_form': context['scheduled_limits']}


def release_invocation(pid, data, context):
    """Resolve only a verified member of the pinned version, never the active version."""
    from app.bootstrap.task_loader import resolve_main_file
    from app.bootstrap.release_files import release_dir
    if (data.get('pid', pid) != pid or data['version'] != context['version']
            or data['status'] not in ('ready', 'applied')):
        raise ValueError('指定任务版本尚未检查通过。')
    root = release_dir(pid, data['version'])
    code = root / 'code'
    source = context.get('source')
    entry = context.get('entry')
    if source == 'scheduled':
        # The absolute path in pre-upgrade schedule snapshots already pins the
        # exact file. Never use an arbitrary path or the current schedule here.
        try:
            scheduled = Path(scheduled_fields(pid, context)['main_file_path']).relative_to(code).as_posix()
        except ValueError:
            raise ValueError('计划入口不属于指定任务版本，请核对后重新提交。') from None
        if entry is not None and entry != scheduled:
            raise ValueError('计划入口与保存的执行路径不一致，请核对后重新提交。')
        entry = scheduled
    elif not entry and source == 'retry':
        from app.bootstrap.operations import read_run
        original = read_run(context['retry_of']) or {}
        provenance = original.get('code_version') or {}
        if original.get('pid') == pid and provenance.get('task_release') == data['version']:
            entry = provenance.get('entry')
    elif not entry and source == 'trial':
        # Trials accepted by the old UI always targeted the package default.
        entry = data['main_file']
    elif not entry:
        from app.bootstrap.release_controls import effective_entry
        selected = effective_entry(data)
        if selected == data['main_file']:
            entry = selected
    if not isinstance(entry, str) or not entry.endswith('.py') or not any(f['path'] == entry for f in data['manifest']):
        raise ValueError('无法确认请求在指定版本中的入口文件，请核对后重新提交。')
    path = resolve_main_file(code, entry)
    if path != code / entry:
        raise ValueError('入口文件与版本清单路径不一致。')
    return dict(main_file=entry, main_file_path=str(path), python_executable=str(root / data['python']))


def historical_invocation(pid, context):
    """Resolve the frozen invocation of a replay request queued before its retirement."""
    from app.bootstrap.task_loader import resolve_main_file
    from app.bootstrap.release_files import release_dir
    from app.bootstrap.version_registry import release
    version = context['version']
    data = release(pid, version)
    root = release_dir(pid, version)
    if data['status'] not in ('ready', 'applied'):
        raise ValueError('历史版本未就绪或已经清理。')
    try:
        entry = resolve_main_file(root / 'code', context['entry'])
        python = root / data['python']
        with entry.open('rb') as stream:
            checksum = hashlib.file_digest(stream, 'sha256').hexdigest()
    except OSError as exc:
        raise ValueError('历史版本文件不可读取。') from exc
    if not python.is_file() or checksum != context['entry_sha256']:
        raise ValueError('历史入口或运行环境不可用，或入口校验值已变化。')
    return entry, python


def _base_spec(pid, context):
    """Return the spec and any already-read trial release. Never replace a pinned entry."""
    if context.get('replay_of'):
        from app.bootstrap.version_registry import task
        record = task(pid)
        if record.get('deleted_at') or record.get('pending'):
            raise ValueError('任务已删除或正在发布，请稍后核对。')
        entry, python = historical_invocation(pid, context)
        current = task_loader.get_task_spec(pid) or {}
        spec = dict(current, pid=pid, task_name=current.get('task_name') or record['task_name'],
                    group_name=record['group_name'], folder_name=record['folder_name'],
                    main_file_path=entry, python_executable=python, error=None, main_file_error='')
        return spec, None
    if context.get('source') == 'trial' and context.get('version'):
        from app.bootstrap import release_files, version_registry
        record = version_registry.task(pid)
        candidate = version_registry.release(pid, context['version'])
        if record.get('deleted_at') or record.get('pending'):
            raise ValueError('任务已删除或正在发布，请稍后核对。')
        root = release_files.release_dir(pid, candidate['version'])
        spec = task_loader.load_task_spec(record['group_name'], record['folder_name'], root / 'code',
                                          pid_override=pid, main_file=candidate['main_file'], defer_entry=True)
        spec.update(pid=pid, task_name=record['task_name'], timeout_seconds=600)
        return spec, candidate
    return task_loader.get_task_spec(pid), None


def _run_fields(spec, context, policy):
    fields = dict(source=context.get('source', 'manual'),
                  parameters=context.get('parameters', policy['parameters']),
                  business_date=context.get('business_date', ''),
                  retry_attempt=context.get('retry_attempt', 0), retry_of=context.get('retry_of', ''),
                  requested_version=context.get('version', ''), request_id=context.get('request_id', ''),
                  scheduled_time=context.get('scheduled_time', ''), dir_name=spec.get('dir_name'),
                  group_name=spec.get('group_name'), folder_name=spec.get('folder_name'))
    if context.get('downtime'):
        fields['downtime'] = context['downtime']
    if context.get('replay_of'):
        fields.update(replay_of=context['replay_of'], expected_entry_sha256=context['entry_sha256'],
                      original_source=context['original_source'])
        if 'test_connections' in context:
            fields['test_connections'] = context['test_connections']
    return fields


def resolve_invocation(pid, context):
    """Check current eligibility, then resolve the exact version accepted at submission."""
    source, replay = context.get('source'), context.get('replay_of')
    spec, candidate = _base_spec(pid, context)
    if spec is None:
        if source == 'scheduled':
            raise PlanCancelled('任务已删除或不可用，旧计划不再执行。')
        raise ValueError('task not found: {}'.format(pid))
    if spec.get('error'):
        raise ValueError('invalid task config for {}: {}'.format(pid, spec.get('error')))
    if spec.get('main_file_error'):
        raise ValueError('task entry file is invalid for {}: {}'.format(pid, spec.get('main_file_error')))

    policy = operational_policy.load('task', pid)
    if context.get('downtime'):
        verify_downtime(spec, context, policy)
        admission.check_downtime_maintenance(context['scheduled_time'])
        # Older gap receipts pinned the schedule revision and release only.
        context = dict(context, entry=spec['main_file'])
    if source == 'scheduled':
        spec = scheduled_invocation(pid, spec, context)
    if (replay or source in ('backfill', 'retry')) and not policy['idempotent']:
        raise ValueError('任务未声明可安全重复执行。')
    if context.get('version') and not replay:
        from app.bootstrap.version_registry import release
        data = candidate if source == 'trial' else release(pid, context['version'])
        spec = {**spec, **release_invocation(pid, data, context)}

    task = TaskInvocation.from_spec(pid, spec, trial_replay=replay and source == 'trial')
    return ResolvedInvocation(task, spec.get('schedule_form') or {}, policy, _run_fields(spec, context, policy))
