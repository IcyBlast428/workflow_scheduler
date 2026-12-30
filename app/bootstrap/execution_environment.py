"""Prepare the worker command, connection scope and version-specific environment."""
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from app.bootstrap.dispatch_spec import TaskInvocation
from app.bootstrap.global_vars import BASE_DIR


@dataclass
class PreparedLaunch:
    root: Path
    command: list
    env: dict = field(repr=False)
    options: dict
    isolated_unit: str | None


def _resource_limit(limits, key, environment, default):
    ceiling = max(0, int(os.environ.get(environment, str(default))))
    requested = max(0, int(limits.get(key, ceiling)))
    return min(requested, ceiling) if requested and ceiling else requested or ceiling


def _scope_connections(env, pid, current, policy):
    from app.bootstrap import admission
    from app.bootstrap.connection_settings import business_profile, task_database_key
    database_key = task_database_key()
    for key in ('WFS_SECRET_KEY', 'WFS_CONNECTIONS_KEY', 'WFS_TASK_DATABASE_KEY', 'WFS_ADMIN_PASSWORD_HASH',
                'WFS_USERS_JSON', 'WFS_GITLAB_WEBHOOK_TOKEN', 'WFS_TASK_CONNECTIONS_JSON'):
        env.pop(key, None)
    restricted = admission.connection_environment(pid)
    if current.get('source') == 'trial':
        mapping = current.get('test_connections', policy['test_connections'])
        current['test_connections'] = mapping
        selected = {}
        for original, test in mapping.items():
            profile = business_profile(test)
            if not profile or not profile.get('enabled', True):
                raise ValueError('测试连接不可用：' + test)
            selected[original] = {**profile, 'id': original}
        restricted = json.dumps(selected, ensure_ascii=True)
    if restricted is None:
        from app.bootstrap.global_vars import CONFIG_DIR
        if database_key:
            env['WFS_TASK_DATABASE_KEY'] = database_key
        env['WFS_TASK_CONFIG_DIR'] = str(CONFIG_DIR)
        return env

    allowed = {
        'PATH', 'HOME', 'USER', 'LOGNAME', 'LANG', 'LC_ALL', 'LC_CTYPE', 'TZ',
        'TMPDIR', 'TMP', 'TEMP', 'SYSTEMROOT', 'WINDIR', 'COMSPEC', 'PATHEXT', 'USERPROFILE',
        'APPDATA', 'LOCALAPPDATA', 'HOMEDRIVE', 'HOMEPATH', 'PYTHONPATH', 'PYTHONIOENCODING',
        'PYTHONDONTWRITEBYTECODE', 'WFS_ENV', 'WFS_DATA_DIR', 'WFS_TASK_ID',
        'WFS_TASK_ROOT', 'WFS_TASK_DATA_DIR', 'WFS_OUTPUT_DIR', 'WFS_RUN_ID',
        'WFS_PARAMETERS_JSON', 'WFS_BUSINESS_DATE', 'WFS_EXECUTION_SOURCE',
    }
    scoped = {key: value for key, value in env.items() if key.upper() in allowed}
    scoped['WFS_TASK_CONNECTIONS_JSON'] = restricted
    return scoped


def _output_paths(env, pid, current, task_root, run_id):
    from app.bootstrap.global_vars import DATA_DIR
    from app.bootstrap.task_artifacts import output_directory
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,199}', str(pid)):
        return None, None
    trial = current.get('source') == 'trial'
    data_dir = Path(DATA_DIR) / ('trial-data' if trial else 'task-data') / pid
    data_dir.mkdir(parents=True, exist_ok=True)
    _, _, output_dir = output_directory(pid, run_id, create=True, trial=trial)
    env.update(WFS_TASK_DATA_DIR=str(data_dir.resolve()), WFS_TASK_ID=pid,
               WFS_OUTPUT_DIR=str(output_dir.resolve()), WFS_RUN_ID=run_id, WFS_TASK_ROOT=str(task_root))
    current['output_layout'] = 'per-run-v1'
    return data_dir, output_dir


def _sdk_path(env, provenance, task_root, python_executable):
    if provenance.get('shared_sdk_package'):
        env['PYTHONPATH'] = ''
        return Path(python_executable).parent.parent
    if provenance.get('shared_sdk_sha256'):
        from app.bootstrap.shared_sdk import verify
        if not verify(task_root.parent, provenance['shared_sdk_sha256']):
            raise ValueError('公共 SDK 快照校验失败。')
        sdk_root = task_root.parent / 'shared-sdk'
        env['PYTHONPATH'] = str(sdk_root)
        return sdk_root
    env['PYTHONPATH'] = os.pathsep.join(filter(None, (str(BASE_DIR.parent), env.get('PYTHONPATH'))))


def prepare_launch(task: TaskInvocation, current, policy, limits, run_id):
    entry = Path(task.main_file_path).resolve()
    task_root = entry.parent
    provenance = current['code_version']
    env = os.environ.copy()
    if provenance.get('task_release'):
        from app.bootstrap.task_packages import storage_root
        root = storage_root().resolve()
        task_root = root.joinpath(*entry.relative_to(root).parts[:4])
        env['PYTHONDONTWRITEBYTECODE'] = '1'
    current['failure_thresholds'] = [policy.get('failure_warn', 3), policy.get('failure_high', 5)]
    parameters = current.get('parameters', policy['parameters'])
    business_date = current.get('business_date') or ''
    env.update(WFS_PARAMETERS_JSON=json.dumps(parameters, ensure_ascii=True), WFS_BUSINESS_DATE=business_date,
               WFS_EXECUTION_SOURCE=current.get('original_source') or current.get('source', 'scheduled'),
               PYTHONIOENCODING='utf-8')
    current.update(parameters=parameters, business_date=business_date)
    data_dir, output_dir = _output_paths(env, task.pid, current, task_root, run_id)
    env = _scope_connections(env, task.pid, current, policy)
    sdk_root = _sdk_path(env, provenance, task_root, task.python_executable)
    command = [task.python_executable or sys.executable, '-u', str(Path(__file__).with_name('worker.py')),
               '--memory-mb', str(_resource_limit(limits, 'memory_mb', 'WFS_TASK_MEMORY_MB', 0)),
               '--cpu-seconds', str(_resource_limit(limits, 'cpu_seconds', 'WFS_TASK_CPU_SECONDS', 0)),
               '--file-mb', str(_resource_limit(limits, 'file_mb', 'WFS_TASK_FILE_MB', 100)),
               '--task-root', str(task_root), str(entry)]
    options = ({'creationflags': subprocess.CREATE_NEW_PROCESS_GROUP, 'executable': command[0]}
               if os.name == 'nt' else {'start_new_session': True})
    isolated_unit = None
    if policy['isolation'] == 'systemd':
        from app.bootstrap.task_isolation import wrapper
        command, env, isolated_unit = wrapper(command, env, task_root, sdk_root, data_dir, output_dir,
                                              run_id, policy['resources'])
        current['systemd_unit'] = isolated_unit
    return PreparedLaunch(task_root, command, env, options, isolated_unit)
