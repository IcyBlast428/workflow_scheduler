"""Coordinate a durable release intent, scheduler acknowledgement and recovery.

Code preparation, source validation and scheduler registration are separate from
registry transactions. Only the service that owns the scheduler performs recovery.
"""
import logging

from app.bootstrap import coordination, release_controls, release_files, version_registry
from app.bootstrap.timebase import business_now
from app.shared.errors import PackageError

logger = logging.getLogger(__name__)


def _validate_target(record, data, revision, rollback):
    if record['revision'] != revision or record.get('deleted_at') or record.get('pending'):
        raise PackageError('任务状态已变化，请刷新后重新发布。', 409)
    if data['status'] not in ('ready', 'applied'):
        raise PackageError('此版本还未通过环境检查。', 409)
    if rollback and (not data.get('published_at')):
        raise PackageError('只能回滚到曾成功发布过的版本。', 409)
    if not rollback and data.get('base_version') != record.get('active_version'):
        raise PackageError('预览后当前版本发生变化，请重新上传以核对差异，或选择已发布版本回滚。', 409)


def _verify_files(data, receipt, rollback, expected_entry):
    pid, version = data['pid'], data['version']
    selected = release_controls.effective_entry(data)
    if ((receipt.get('require_trial') and receipt['trial_entry'] != selected)
            or (expected_entry is not None and expected_entry != selected)):
        raise PackageError('调度入口已变化，请刷新预览后重新确认。', 409)
    if selected not in {f['path'] for f in data['manifest'] if f['path'].endswith('.py')}:
        raise PackageError('任务包缺少当前调度配置使用的入口文件，请保留入口后重新上传。', 409)
    root = release_files.release_dir(pid, version)
    if not rollback:
        from app.bootstrap.business_db_policy import enforce as enforce_database_access
        try:
            data['database_access'] = enforce_database_access(root / 'code')
        except ValueError as exc:
            raise PackageError(str(exc)) from exc
    if data.get('shared_sdk_sha256') and (not data.get('shared_sdk_package')):
        from app.bootstrap.shared_sdk import verify
        if not verify(root, data['shared_sdk_sha256']):
            raise PackageError('公共 SDK 快照校验失败。', 409)
    if release_files.checksum(release_files.manifest(root / 'code')) != data['checksum'] or not (root / data['python']).is_file():
        raise PackageError('版本文件或环境校验失败，请重新准备或上传。', 409)


def _activation_intent(previous, data, actor):
    record = dict(previous)
    version = data['version']
    record['pending'] = {'previous': previous, 'version': version, 'actor': actor}
    record['active_version'] = version
    if data.get('git_source'):
        record['git_source'] = data['git_source']
        record['task_name'] = data.get('task_name') or record['task_name']
        record['git_defaults'] = dict(main_file=data['main_file'], task_name=record['task_name'])
        record.update(group_name=data['git_source']['group_name'], folder_name=data['git_source']['folder_name'])
    elif record.get('git_source'):
        record['git_source'] = {**record['git_source'], 'sha': '', 'fingerprint': ''}
    return record


def _finish(pending, record, outcome):
    """Read back both rows if the commit reply is lost, including during compensation."""
    revision = pending['revision']
    try:
        return version_registry.finish_activation(record, outcome, expected=revision)
    except Exception:
        saved = version_registry.task(record['pid'])
        if (saved['revision'] != revision + 1 or saved.get('pending')
                or saved.get('active_version') != record.get('active_version')
                or saved.get('last_published_at') != record.get('last_published_at')
                or saved.get('last_published_by') != record.get('last_published_by')):
            raise
        stored = version_registry.release(record['pid'], outcome['version'])
        if any(stored.get(k) != outcome.get(k) for k in
               ('status', 'message', 'published_at', 'published_by', 'publish_reason')):
            raise
        return saved


def _confirm(pending, data, actor, reason):
    from app.bootstrap.schedule_config import load_schedule

    record = dict(pending)
    previous = record.pop('pending')['previous']
    record.update(last_published_at=str(business_now()), last_published_by=actor)
    if not previous.get('active_version'):
        record['generate_initial_description'] = True
    try:
        schedule = load_schedule(record['pid'])
    except ValueError:
        schedule = None
    # Retain the original release for compensation if this transaction is rolled back.
    outcome = dict(data, status='applied', message='调度器已确认此版本。', published_at=record['last_published_at'],
                   published_by=actor, publish_reason=reason.strip(), schedule_snapshot=schedule)
    return _finish(pending, record, outcome)


def _restore(pending, data, message):
    previous = pending['pending']['previous']
    # A failed rollback must not replace a previously published version's receipt.
    candidate = data if data.get('published_at') else dict(data, status='ready', message=message)
    return _finish(pending, previous, candidate)


def _restore_schedule(previous, refresh):
    from app.bootstrap.schedule_sync import remove_schedule

    pid = previous['pid']
    if previous.get('active_version'):
        refresh(task_pid=pid, action='refresh')
    else:
        remove_schedule(pid)


def _activate(record, data, actor, reason, refresh):
    pid = record['pid']
    pending = version_registry.write_task(_activation_intent(record, data, actor), expected=record['revision'])
    try:
        refresh(task_pid=pid, action='refresh')
        return _confirm(pending, data, actor, reason)
    except Exception as exc:
        previous = _restore(pending, data, '激活失败，已恢复上一版本；请检查配置后重试。')
        try:
            _restore_schedule(previous, refresh)
        except Exception:
            logger.exception('old package scheduler restoration failed %s', pid)
            raise PackageError('发布失败，版本已还原，调度恢复未确认，请核对当前计划。', 409) from exc
        raise PackageError('发布失败，上一版本仍保留：' + str(exc), 409) from exc


def publish(pid, version, revision, actor, *, rollback, reason, expected_entry, validate_source, refresh):
    from app.bootstrap import admission

    if not isinstance(reason, str) or len(reason) > 500:
        raise PackageError('发布说明最多 500 字。')
    # Neither remote checks nor trial history reads should block configuration writers.
    candidate = version_registry.release(pid, version)
    if not rollback:
        validate_source(candidate)
    receipt = release_controls.enforce(candidate)
    with coordination.configuration_lock:
        record = version_registry.task(pid)
        data = version_registry.release(pid, version)
        if (record['pid'], data['pid'], data['version']) != (pid, pid, version):
            raise PackageError('任务或版本编号与注册表不符，请核对。', 409)
        _validate_target(record, data, revision, rollback)
        if record.get('active_version') == version:
            with admission.lock:
                release_controls.recheck(receipt)
            return record
        _verify_files(data, receipt, rollback, expected_entry)
        # Take the admission lock only after hashing, then recheck the release policy.
        with admission.lock:
            release_controls.recheck(receipt)
            return _activate(record, data, actor, reason, refresh)


def recycle(pid, revision, actor, restore=False):
    from app.bootstrap.schedule_config import disable_saved_schedule_for_recycle
    from app.bootstrap.schedule_sync import remove_schedule

    with coordination.configuration_lock:
        record = version_registry.task(pid)
        if record['revision'] != revision or record.get('pending'):
            raise PackageError('任务状态已变化，请刷新重试。', 409)
        if bool(record.get('deleted_at')) != bool(restore):
            raise PackageError('任务已删除或已恢复，请刷新。', 409)
        # Restoring a package must not re-enable its former schedule.
        disable_saved_schedule_for_recycle(pid, actor=actor)
        remove_schedule(pid)
        if restore:
            record.update(deleted_at=None, restored_by=actor)
        else:
            record.update(deleted_at=str(business_now()), deleted_by=actor)
        return version_registry.write_task(record, expected=revision)


def recover(*, is_preparing):
    """Only on scheduler bootstrap under the data-directory lease, before job discovery."""
    for pid, record in version_registry.registry().items():
        intent = record.get('pending')
        if intent:
            data = version_registry.release(pid, intent['version'])
            _restore(record, data, '上次发布中断，已恢复之前版本，请重新确认发布。')
        for item in version_registry.versions_for_task(pid):
            if item['status'] != 'preparing' or is_preparing(pid, item['version']):
                continue
            data = version_registry.release(pid, item['version'])
            if data['status'] == 'preparing':
                data.update(status='failed', message='服务重启中断了依赖准备，可重新检查。')
                version_registry.write_release(data)
