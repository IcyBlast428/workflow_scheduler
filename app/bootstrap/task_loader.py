import json
import re
from dataclasses import dataclass
from pathlib import Path
import time
import copy

from app.bootstrap.global_vars import TASK_DIR
from app.bootstrap.task_cache import catalogs as _cache, invalidate_task_cache, lock as _cache_lock


VALID_TRIGGERS = {'interval', 'date', 'cron', 'window'}
PID_PATTERN = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_-]*$')
DEFAULT_MAIN_FILE = 'main.py'


def _is_hidden_name(name):
    return bool(re.findall(r'^\W', name))


def _as_bool(raw_value, default=False):
    if raw_value in (None, ''):
        return default
    return str(raw_value).strip().lower() in {'1', 'true', 'yes', 'on'}


def _as_int(raw_value, default=0, minimum=0):
    if raw_value in (None, ''):
        return default
    value = int(raw_value)
    if value < minimum:
        raise ValueError('value must be greater than or equal to {}'.format(minimum))
    return value


def _json_loads(value, default=None):
    if not value:
        return default if default is not None else {}
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default if default is not None else {}


def list_python_entry_files(task_dir):
    task_dir = Path(task_dir)
    if not task_dir.exists():
        return []
    return [
        str(path.relative_to(task_dir)).replace('\\', '/')
        for path in sorted(task_dir.glob('*.py'), key=lambda item: item.name)
        if path.is_file() and not _is_hidden_name(path.name)
    ]


def _has_python_entry_candidate(task_dir):
    """只有包含直接 Python 入口候选文件的目录才认为是任务目录。"""
    return bool(list_python_entry_files(task_dir))


def resolve_main_file(task_dir, main_file):
    if not main_file:
        raise ValueError('MAIN_FILE is required')

    task_dir = Path(task_dir)
    # A fully resolved direct entry with its canonical parent already in hand
    # needs no second walk of the same directory. Retain the general checks
    # (and their errors) for links, nested files and noncanonical roots.
    if (task_dir.is_absolute() and isinstance(main_file, str)
            and re.fullmatch(r'[a-zA-Z0-9_-][a-zA-Z0-9_.-]*\.py', main_file)):
        try:
            direct = (task_dir / main_file).resolve(strict=True)
            if direct.parent == task_dir and direct.is_file():
                return direct
        except (OSError, RuntimeError):
            pass
    task_dir = task_dir.resolve()
    main_path = (task_dir / main_file).resolve()
    try:
        # 防止通过 ../ 跳出任务目录，只允许任务执行自己的目录内文件。
        main_path.relative_to(task_dir)
    except ValueError:
        raise ValueError('MAIN_FILE must stay inside the task directory')

    if not main_path.is_file():
        raise ValueError('MAIN_FILE does not exist: {}'.format(main_file))
    return main_path




def infer_main_file(task_dir):
    task_dir = Path(task_dir)
    if (task_dir / DEFAULT_MAIN_FILE).is_file():
        return DEFAULT_MAIN_FILE
    options = list_python_entry_files(task_dir)
    if len(options) == 1:
        return options[0]
    return ''


def iter_task_directories(task_root=TASK_DIR):
    task_root = Path(task_root)
    if not task_root.exists():
        return

    # 任务目录固定为 app/jobs/<group>/<task>，隐藏目录和非目录均跳过。
    for group_dir in sorted(task_root.iterdir(), key=lambda path: path.name):
        if _is_hidden_name(group_dir.name) or not group_dir.is_dir():
            continue
        for task_dir in sorted(group_dir.iterdir(), key=lambda path: path.name):
            if _is_hidden_name(task_dir.name) or not task_dir.is_dir():
                continue
            # 纯分类目录不展示为任务；至少要有一个直接的 .py 入口候选文件。
            if not _has_python_entry_candidate(task_dir):
                continue
            yield group_dir.name, task_dir.name, task_dir


def _load_task_config_records(db):
    return db.execute_query_sql("""SELECT pid, group_name, folder_name, task_name, main_file, enabled,
            max_instances, timeout_seconds, trigger_type, schedule_type, schedule_json,
            trigger_json, updated_at, version, updated_by FROM wfs_task_config ORDER BY updated_at DESC""",return_json=True)


def build_task_pid(group_name, folder_name):
    return '{}__{}'.format(group_name, folder_name)


def _record_maps(db=None):
    if db is None:
        from app.bootstrap.database import GaussDB
        with GaussDB() as connection:
            return _record_maps(connection)
    by_pid = {}
    for row in _load_task_config_records(db):
        # PID 是任务配置唯一主键，不再按旧的 folder_name 或 group/folder 做兜底匹配。
        pid = row.get('pid')
        if pid and pid not in by_pid:
            by_pid[pid] = row
    return by_pid


def _record_belongs_to_task(record, group_name, folder_name, pid):
    """任务配置只按 PID 归属，group/folder 只是扫描和展示元数据。"""
    return bool(record and record.get('pid') == pid)


def _apply_record(spec, record):
    if not record:
        return

    # 数据库中的前端配置覆盖目录推断值；目录只负责发现任务代码。
    spec['config_record'] = record
    spec['task_name'] = record.get('task_name') or spec['task_name']
    spec['main_file'] = record.get('main_file') or spec['main_file']
    spec['max_instances'] = _as_int(record.get('max_instances'), default=spec['max_instances'], minimum=1)
    spec['timeout_seconds'] = _as_int(record.get('timeout_seconds'), default=spec['timeout_seconds'], minimum=0)
    spec['schedule_type'] = record.get('schedule_type') or ''
    spec['trigger'] = record.get('trigger_type') or ''
    spec['schedule_rules'] = _json_loads(record.get('trigger_json'), {})
    spec['schedule_form'] = _json_loads(record.get('schedule_json'), {})
    spec['schedule_configured'] = bool(spec['trigger'] and spec['schedule_rules'])
    spec['schedule_enabled'] = _as_bool(record.get('enabled'), default=False)
    spec['start_enabled'] = spec['schedule_enabled'] and spec['schedule_configured']
    spec['raw_start'] = 'true' if spec['start_enabled'] else 'false'
    spec['schedule_source'] = 'database'


def load_task_spec(group_name, folder_name, task_dir, records_by_pid=None, pid_override=None,
                    *, main_file=None, main_file_options=None, task_name='', defer_entry=False):
    task_dir = Path(task_dir)
    if main_file is None:
        main_file = infer_main_file(task_dir).strip()
    if main_file_options is None:
        main_file_options = list_python_entry_files(task_dir)
    pid = pid_override or build_task_pid(group_name, folder_name)

    # spec 是调度器、API 和前端共用的任务描述结构，新增字段时优先在这里集中补齐默认值。
    spec = {
        'group_name': group_name,
        'folder_name': folder_name,
        'task_dir': task_dir,
        'dir_name': '/{}/{}'.format(group_name, folder_name),
        'config_path': None,
        'config_base': None,
        'config': {},
        'pid': pid,
        'task_name': task_name,
        'raw_start': 'false',
        'start_enabled': False,
        'trigger': '',
        'schedule_rules': {},
        'schedule_type': '',
        'schedule_form': {},
        'schedule_source': 'unconfigured',
        'schedule_configured': False,
        'schedule_enabled': False,
        'max_instances': 1,
        'timeout_seconds': 0,
        'main_file': main_file,
        'main_file_path': None,
        'main_file_options': main_file_options,
        'python_executable': '',
        'python_source': 'unprepared',
        'error': None,
        'main_file_error': '',
        'config_record': None,
    }

    record = None
    if records_by_pid is not None:
        candidate = records_by_pid.get(pid)
        if _record_belongs_to_task(candidate, group_name, folder_name, pid):
            record = candidate
    try:
        _apply_record(spec, record)
    except Exception as exc:
        spec['error'] = str(exc)

    if spec['pid'] and not PID_PATTERN.match(spec['pid']):
        spec['error'] = 'PID must use letters, numbers, hyphen or underscore'

    if not defer_entry:
        _resolve_entry(spec)
    return spec


def _resolve_entry(spec):
    try:
        spec['main_file_path'] = resolve_main_file(spec['task_dir'], spec.get('main_file'))
    except Exception as exc:
        spec['main_file_error'] = str(exc)
        if spec.get('managed') and not spec['error']:
            spec['error'] = spec['main_file_error']


@dataclass
class _TaskCatalog:
    created: float
    specs: list
    by_pid: dict
    revision: str | None
    complete: bool = False

    def resolve(self, pid):
        # Under _cache_lock. Only completed entries escape the lock and those
        # are never mutated again. List and dispatch share the same snapshot.
        if self.complete:
            return
        rows = self.specs if pid is None else (self.by_pid.get(pid),)
        for spec in rows:
            if (spec and spec.get('managed') and spec.get('main_file_path') is None
                    and not spec.get('main_file_error')):
                _resolve_entry(spec)
        if pid is None:
            self.complete = True


def _task_catalog(task_root, max_age, revision=None, *, pid=None):
    """Share registry, configuration and version checks. Resolve only requested entries."""
    task_root = TASK_DIR if task_root is None else task_root
    key = str(task_root)
    with _cache_lock:
        cached = _cache.get(key)
        if (cached and (revision is None or cached.revision == revision)
                and time.monotonic() - cached.created < max_age):
            cached.resolve(pid)
            return cached
        specs = _discover_task_specs(task_root)
        by_pid = _index_task_specs(specs)
        catalog = _TaskCatalog(0, specs, by_pid, revision)
        catalog.resolve(pid)
        catalog.created = time.monotonic()
        _cache[key] = catalog
        return catalog


def discover_task_specs(task_root=None, *, max_age=3, revision=None):
    """返回独立副本。Web 读到新版调度目录时立即刷新，即使本地缓存尚未过期。"""
    return copy.deepcopy(_task_catalog(task_root, max_age, revision).specs)


def get_task_spec(pid, task_root=None, *, max_age=3):
    """单次派发只复制目标任务，未发布或已删除的任务返回 None。"""
    spec = _task_catalog(task_root, max_age, pid=pid).by_pid.get(pid)
    return copy.deepcopy(spec) if spec is not None else None


def discovery(records_by_pid=None, *, defer_entry=False):
    """只发现注册表中的已激活版本，草稿和准备中的版本不会进入调度列表。"""
    from app.bootstrap import release_files, version_registry
    from app.bootstrap.database import GaussDB
    # One lease for the three read phases. Release it before touching the filesystem.
    with GaussDB() as db:
        if records_by_pid is None:
            records_by_pid = _record_maps(db)
        managed, releases = version_registry.active_releases(db)
    storage = release_files.storage_root()
    result = []
    for pid, record in managed.items():
        data = releases.get((pid, record['active_version']))
        if data is None:
            raise RuntimeError('Active task release is missing: ' + pid)
        root = release_files.checked_release_dir(storage, pid, data['version'], catalog=True)
        code = root / 'code'
        spec = load_task_spec(
            record['group_name'], record['folder_name'], code, records_by_pid, pid_override=pid,
            main_file=data['main_file'], task_name=record['task_name'], defer_entry=defer_entry,
            main_file_options=[item['path'] for item in data['manifest'] if item['path'].endswith('.py')],
        )
        if spec['main_file_error'] and not spec['error']:
            spec['error'] = spec['main_file_error']
        spec.update(managed=True, task_release=data['version'], package_sha256=data['checksum'],
                    task_description=record.get('task_description'),
                    initial_description_pending=bool(record.get('generate_initial_description') and not record.get('pending')),
                    python_executable=str(root / data['python']), python_source='任务版本独立环境')
        result.append(spec)
    return result


def _discover_task_specs(task_root=TASK_DIR):
    # 调度依据版本注册表，不把工作区任意新目录视为已发布任务。
    return discovery(defer_entry=True)


def _index_task_specs(specs):
    by_pid = {}
    duplicates = {}
    for spec in specs:
        pid = spec.get('pid')
        if not pid:
            continue
        if pid in by_pid:
            duplicates.setdefault(pid, [by_pid[pid]]).append(spec)
        else:
            by_pid[pid] = spec

    # 保留首项与原来的按序查找一致，所有重名项都标为无效，不能派发。
    for pid, entries in duplicates.items():
        locations = ', '.join(item.get('dir_name') or pid for item in entries)
        for spec in entries:
            spec['error'] = 'duplicate PID found in {}'.format(locations)
    return by_pid
