"""Editable task documentation with a once-only fill after first publication."""

import json

from app.bootstrap.database import GaussDB
from app.bootstrap.task_loader import invalidate_task_cache
from app.bootstrap.task_packages import PackageError
from app.bootstrap.task_source import SourceError, read_source

MAX_LENGTH = 10000


def can_edit(capabilities):
    return bool({'schedule', 'publish'}.intersection(capabilities))


def _legacy_text(schedule_form):
    value = schedule_form.get('description') if isinstance(schedule_form, dict) else None
    return value if isinstance(value, str) and value.strip() else ''


def needs_initial(spec):
    return bool(spec.get('initial_description_pending') and not spec.get('task_description')
                and not _legacy_text(spec.get('schedule_form')))


def describe(spec, capabilities):
    saved = spec.get('task_description')
    legacy = _legacy_text(spec.get('schedule_form'))
    text, source, revision = '', 'empty', 0
    if saved:
        text, source, revision = saved['text'], saved['source'], saved['revision']
    elif legacy:
        text, source = legacy, 'manual'
        revision = int((spec.get('config_record') or {}).get('version') or 1)
    elif spec.get('task_dir'):
        try:
            readme = read_source(spec, 'README.md')
            if readme['kind'] == 'text' and readme['content'].strip():
                text, source = readme['content'][:64000], 'readme'
        except (SourceError, OSError):
            pass
    return dict(text=text, source=source, revision=revision, code_version=spec.get('task_release', ''),
                can_edit=bool(spec.get('task_release')) and can_edit(capabilities),
                initial_pending=needs_initial(spec))


def _persist(pid, code_version, text, *, revision=None, main_file=None):
    """Serialize final writes with release activation and schedule entry changes.

    Inference takes place outside the transaction. Only its final, still-current
    output can fill an empty description. Editing documentation must not advance
    the package revision or invalidate a maintainer's release preview.
    """
    automatic = main_file is not None
    with GaussDB() as db:
        db.begin_transaction()
        rows = db.execute_query_sql('SELECT payload FROM wfs_package_tasks WHERE pid=? FOR UPDATE',
                                    params=(pid,))
        record = json.loads(rows[0][0]) if rows else {}
        if not record.get('active_version') or record.get('deleted_at'):
            if automatic:
                return None
            raise PackageError('任务不存在或已移入回收站。', 404)
        if record.get('pending') or record['active_version'] != code_version:
            if automatic:
                return None
            raise PackageError('任务版本已变化，请刷新后再保存说明。', 409)

        # 首次配置可能还没有可锁定的行；共享锁也覆盖此时并发插入的入口或旧版说明。
        db.execute_sql('LOCK TABLE wfs_task_config IN SHARE MODE')
        rows = db.execute_query_sql('SELECT main_file,schedule_json,version FROM wfs_task_config WHERE pid=?',
                                    params=(pid,))
        entry, form, schedule_version = rows[0] if rows else ('', '{}', 0)
        legacy = _legacy_text(json.loads(form or '{}'))
        previous = record.get('task_description')
        current_revision = previous['revision'] if previous else (int(schedule_version) if legacy else 0)
        if automatic:
            if previous or legacy or not record.get('generate_initial_description'):
                return None
            if not entry:
                release_rows = db.execute_query_sql(
                    'SELECT payload FROM wfs_task_releases WHERE pid=? AND version=?', params=(pid, code_version))
                entry = json.loads(release_rows[0][0])['main_file'] if release_rows else ''
            if entry != main_file:
                return None
        elif revision != current_revision:
            raise PackageError('任务说明已发生变化，请查看最新说明后再保存。', 409)

        saved = dict(text=text, source='ai' if automatic else 'manual', revision=current_revision + 1)
        record['task_description'] = saved
        db.execute_sql('UPDATE wfs_package_tasks SET payload=? WHERE pid=?',
                       params=(json.dumps(record, ensure_ascii=False), pid))
        db.set_commit()
    invalidate_task_cache()
    return saved


def save_manual(pid, code_version, revision, text):
    if not isinstance(text, str) or len(text) > MAX_LENGTH or '\x00' in text:
        raise PackageError('任务说明必须是最多 10000 个字符的文本。')
    if type(revision) is not int or revision < 0 or not isinstance(code_version, str) or not code_version:
        raise PackageError('缺少有效的任务说明修订号或任务版本。')
    saved = _persist(pid, code_version, text if text.strip() else '', revision=revision)
    return dict(**saved, code_version=code_version, can_edit=True, initial_pending=False)


def apply_initial(pid, task_release, main_file, text):
    if not main_file or not isinstance(text, str) or not text.strip() or len(text) > MAX_LENGTH or '\x00' in text:
        return False
    return bool(_persist(pid, task_release, text.strip(), main_file=main_file))
