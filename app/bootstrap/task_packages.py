"""Task package API, dependency preparation and release previews.

Existing imports remain valid. The version registry owns metadata writes, while
the coordinator owns publication, rollback, recycling and startup recovery.
"""
import difflib
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import uuid
import zipfile

from app.bootstrap import coordination, release_coordinator, version_registry
from app.bootstrap.release_builder import (
    create as _create, dependency_plan as _dependency_plan, requirements_from_file as _requirements,
    select_entry as _entry, validate_name as _name, validate_path as _path,
)
from app.bootstrap.release_coordinator import recycle
from app.bootstrap.release_files import (
    IDENTIFIER, VERSION, checked_release_dir as _release_dir, checksum as _checksum,
    limits, manifest as _manifest, release_dir, storage_root,
)
from app.bootstrap.task_loader import discovery
from app.bootstrap.timebase import business_now
from app.bootstrap.version_registry import (
    registry, release, release_records, task, write_release as _write_release, write_task as _write_task,
)
from app.shared.errors import PackageError

logger = logging.getLogger(__name__)
_preparing = {}
_prepare_lock = threading.Lock()
_slots = threading.BoundedSemaphore(2)


def stage(blob, fields, actor):
    from app.bootstrap.task_loader import discover_task_specs
    with coordination.configuration_lock:
        pid = fields.get('pid')
        if pid:
            record = task(pid)
            if record.get('deleted_at') or record.get('pending'):
                raise PackageError('回收站或正在发布的任务不能上传版本。', 409)
            selected = fields.get('main_file') or (release(pid, record['active_version'])['main_file'] if record.get('active_version') else '')
        else:
            group = _name(fields.get('group_name', ''), '分类')
            folder = _name(fields.get('folder_name', ''), '目录名称')
            name = str(fields.get('task_name', '')).strip()
            if not name or len(name) > 200:
                raise PackageError('请填写任务名称，最多 200 个字符。')
            if any((s['group_name'] == group and s['folder_name'] == folder for s in discover_task_specs())) or any((s['group_name'] == group and s['folder_name'] == folder for s in registry().values())):
                raise PackageError('该分类下已存在同名目录，请换一个目录名称。', 409)
            record = {'pid': 'task_' + uuid.uuid4().hex, 'group_name': group, 'folder_name': folder, 'task_name': name, 'active_version': None, 'deleted_at': None, 'origin': 'upload', 'created_at': str(business_now()), 'created_by': actor, 'revision': 0}
            selected = fields.get('main_file', '')
        data = _create(record, blob=blob, entry=selected, actor=actor, note=fields.get('note', ''), archive_layout=fields.get('archive_layout', 'auto'))
        if not pid:
            try:
                record = _write_task(record, expected=0)
                data['base_revision'] = record['revision']
                _write_release(data)
            except Exception:
                version_registry.discard_candidate(data['pid'], data['version'])
                raise
        return data

def rebuild(pid, version, revision, actor):
    """Keep the active code/environment immutable while preparing its dependencies anew."""
    with coordination.configuration_lock:
        record, original = task(pid), release(pid, version)
        if record['revision'] != revision or record.get('deleted_at') or record.get('pending'):
            raise PackageError('任务状态已变化，请刷新后重试。', 409)
        if original['status'] not in ('ready', 'applied'):
            raise PackageError('此版本尚未就绪，请直接准备依赖。', 409)
        code = release_dir(pid, version) / 'code'
        if _checksum(_manifest(code)) != original['checksum']:
            raise PackageError('原版本代码校验失败，请重新获取代码。', 409)
        data = _create(record, source=code, entry=original['main_file'], actor=actor,
                       note='使用原代码重新准备依赖：' + version, archive_layout='preserve')
        for key in ('git_source', 'task_name'):
            if key in original:
                data[key] = original[key]
        if original.get('requirements_source') == 'manual':
            data.update(requirements_source='manual', requirements=original['requirements'])
        data['rebuilt_from'] = version
        _write_release(data)
        return data

def prepare(pid, version, entry='', requirements=None):
    with coordination.configuration_lock, _prepare_lock:
        record, data = (task(pid), release(pid, version))
        if record.get('deleted_at') or record.get('pending'):
            raise PackageError('任务当前不能准备版本。', 409)
        if data['status'] == 'preparing':
            return data
        if data['status'] in ('ready', 'applied'):
            return data
        if not _slots.acquire(blocking=False):
            raise PackageError('已有两个版本正在准备依赖，请稍后重试。', 409)
        try:
            data['main_file'] = _entry(data['manifest'], entry or data['main_file'])
            if not data['main_file']:
                raise PackageError('请先选择 Python 入口。')
            if requirements is not None:
                from app.bootstrap.task_dependencies import parse_requirements
                try:
                    data['requirements'] = parse_requirements(requirements)
                except ValueError as exc:
                    raise PackageError(str(exc)) from exc
                data['requirements_source'] = 'manual'
            _dependency_plan(data, release_dir(pid, version) / 'code')
            for key in ('python', 'installed_dependencies', 'dependency_bundle_sha256', 'shared_sdk_package',
                        'shared_sdk_sha256', 'dependency_source', 'prepare_started_at'):
                data.pop(key, None)
            data.update(status='preparing', message='正在创建独立环境并检查任务依赖。', prepare_token=uuid.uuid4().hex)
            _write_release(data)
            _preparing[pid, version] = data['prepare_token']
            thread = threading.Thread(target=_prepare_worker, args=(pid, version, data['prepare_token']), daemon=True, name='task-package-prepare')
            thread.start()
        except Exception:
            _preparing.pop((pid, version), None)
            _slots.release()
            raise
        return data

def _command(command, root, timeout, *, environment=None, secrets=()):
    env = os.environ.copy()
    for key in list(env):
        if key.startswith(('WFS_', 'PIP_', 'PYTHON')):
            env.pop(key, None)
    env.update(PIP_CONFIG_FILE=os.devnull, NETRC=os.devnull)
    env.update(environment or {})
    with tempfile.TemporaryFile() as capture:
        try:
            result = subprocess.run(command, stdout=capture, stderr=subprocess.STDOUT, env=env, executable=command[0] if os.name == 'nt' else None, cwd=Path(__file__).resolve().parents[2] if os.name == 'nt' else root, timeout=timeout, stdin=subprocess.DEVNULL, check=False)
        finally:
            capture.seek(0)
            output = capture.read(512 * 1024).decode('utf-8', errors='replace')
            for secret in secrets:
                if secret:
                    output = output.replace(secret, '***')
            with (root / 'prepare.log').open('a', encoding='utf-8') as log:
                log.write(output)
    if result.returncode:
        error = PackageError('依赖准备失败，请检查仓库连通性、依赖版本及 wheel 与 Python/系统的兼容性。管理员可查看版本目录中的 prepare.log。')
        error.command_output = output
        raise error
    return output

def _install_requirements(python, code, root, requirements, repository, timeout):
    from urllib.parse import urlsplit, quote
    from packaging.utils import parse_wheel_filename
    import base64
    common = [str(python), '-I', '-m', 'pip', '--isolated', '--disable-pip-version-check', '--no-input']
    bundle = root / ('dependency-wheels-' + Path(python).parent.parent.name)
    bundle.mkdir(exist_ok=False)
    effective = root / 'dependencies.requested.txt'
    effective.write_text('\n'.join(requirements) + '\n', encoding='utf-8')
    with tempfile.TemporaryDirectory(prefix='wfs-pip-auth-') as temporary:
        netrc = Path(temporary) / 'credentials'
        username, password = (repository.get('username', ''), repository.get('password', ''))
        credentials = 'machine ' + urlsplit(repository['index_url']).hostname + ' login ' + json.dumps(username) + ' password ' + json.dumps(password) + '\n' if username else ''
        netrc.write_text(credentials, encoding='utf-8')
        if os.name != 'nt':
            netrc.chmod(384)
        redactions = tuple((v for v in (password, quote(password, safe=''), base64.b64encode(f'{username}:{password}'.encode()).decode() if username else '') if v))
        if repository['mode'] == 'offline':
            for line in requirements:
                if not re.fullmatch('[A-Za-z0-9][A-Za-z0-9_.-]*(?:\\[[A-Za-z0-9_,.-]+\\])?==[A-Za-z0-9][A-Za-z0-9.!+_-]*', line):
                    raise PackageError('当前使用离线模式；自动安装请管理员在「依赖仓库」启用 Nexus。离线安装需全部直接及间接依赖使用 package==version，并提供 wheel。')
            arguments = ['--no-index', '--no-deps']
            for wheelhouse in (code / 'wheels', Path(os.environ.get('WFS_TASK_WHEELHOUSE', ''))):
                if wheelhouse.is_dir() and str(wheelhouse) != '.':
                    arguments += ['--find-links', str(wheelhouse)]
        else:
            arguments = ['--index-url', repository['index_url'], '--retries', '1', '--timeout', '15']
            if urlsplit(repository['index_url']).scheme == 'http':
                arguments += ['--trusted-host', urlsplit(repository['index_url']).netloc]
            if repository.get('ca_bundle'):
                arguments += ['--cert', repository['ca_bundle']]
        try:
            _command(common + ['download', '--only-binary=:all:', '--no-cache-dir', '--dest', str(bundle), *arguments, '-r', str(effective)], root, timeout, environment={'NETRC': str(netrc)}, secrets=redactions)
        except PackageError as exc:
            from app.bootstrap.task_dependencies import download_error
            raise PackageError(download_error(getattr(exc, 'command_output', ''), repository['mode'])) from exc
    if sum((p.stat().st_size for p in bundle.iterdir())) > limits()['expanded_bytes']:
        raise PackageError('依赖下载超过版本大小限制。')
    records = []
    hashed = []
    for wheel in sorted(bundle.iterdir()):
        if wheel.is_symlink() or wheel.suffix != '.whl':
            raise PackageError('依赖归档仅接受 wheel。')
        name, version, _, _ = parse_wheel_filename(wheel.name)
        digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
        records.append({'file': wheel.name, 'sha256': digest, 'name': str(name), 'version': str(version)})
        hashed.append(str(name) + '==' + str(version) + ' --hash=sha256:' + digest)
    lock = root / 'dependencies.reproducible.txt'
    lock.write_text('\n'.join(hashed) + '\n', encoding='utf-8')
    _command(common + ['install', '--no-index', '--no-deps', '--require-hashes', '--only-binary=:all:', '--find-links', str(bundle), '-r', str(lock)], root, timeout)
    _command(common + ['check'], root, timeout)
    (root / 'dependencies.lock.txt').write_text(_command(common + ['freeze', '--all'], root, timeout), encoding='utf-8')
    runtime = _command([str(python), '-I', '-c', 'import json,sys,platform; print(json.dumps([list(sys.version_info[:3]),platform.system(),platform.machine()]))'], root, timeout)
    metadata = {'directory': bundle.name, 'wheels': records, 'runtime': json.loads(runtime.strip())}
    (root / 'dependency-bundle.json').write_text(json.dumps(metadata, indent=2), encoding='utf-8')
    return hashlib.sha256(json.dumps(metadata, sort_keys=True).encode()).hexdigest()

def _prepare_worker(pid, version, token):
    """为指定版本冻结环境和 SDK；准备通过不代表业务逻辑已试跑成功。

    token 标识本次准备请求，写入进度或结果前核对，避免过期线程覆盖新请求。
    依赖安装可能执行构建脚本，因此独立环境仍只用于可信任务与依赖。
    """
    try:
        data = release(pid, version)
        if data.get('prepare_token') != token:
            return

        def stage(name):
            if release(pid, version).get('prepare_token') != token:
                raise PackageError('准备请求已过期，请刷新版本。', 409)
            data.update(prepare_stage=name, prepare_started_at=data.get('prepare_started_at') or business_now().isoformat(' '), stage_updated_at=business_now().isoformat(' '))
            _write_release(data)
        stage('校验文件')
        root = release_dir(pid, version)
        code = root / 'code'
        from app.bootstrap.business_db_policy import enforce as enforce_database_access
        try:
            data['database_access'] = enforce_database_access(code)
        except ValueError as exc:
            raise PackageError(str(exc)) from exc
        if _checksum(_manifest(code)) != data['checksum']:
            raise PackageError('暂存代码校验不一致，请重新上传。')
        # A failed attempt may already have written an installation summary.
        # Retry metadata must describe the new interpreter, even with no dependencies.
        for filename in ('dependencies.requested.txt', 'dependencies.lock.txt', 'dependencies.reproducible.txt',
                         'dependency-bundle.json', '.release.json'):
            (root / filename).unlink(missing_ok=True)
        from app.bootstrap.shared_sdk import freeze
        sdk_hash = freeze(root)
        _dependency_plan(data, code, sdk=root / 'shared-sdk')
        env = root / ('environment-' + token)
        timeout = max(30, min(int(os.environ.get('WFS_PACKAGE_PREPARE_SECONDS', '300')), 1800))
        stage('创建独立环境')
        _command([sys.executable, '-I', '-m', 'venv', '--without-pip', str(env)], root, timeout)
        python = env / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
        if data['requirements']:
            from app.bootstrap.task_publishing import repository
            source = repository()
            data['dependency_source'] = {key: source[key] for key in ('mode', 'index_url', 'revision')}
            _command([str(python), '-I', '-m', 'ensurepip', '--default-pip'], root, timeout)
            stage('从 Nexus 安装依赖' if source['mode'] == 'nexus' else '安装离线依赖')
            data['dependency_bundle_sha256'] = _install_requirements(python, code, root, data['requirements'], source, timeout)
            data['installed_dependencies'] = json.loads((root / 'dependency-bundle.json').read_text(encoding='utf-8'))['wheels']
        from packaging.requirements import Requirement
        from packaging.utils import canonicalize_name
        external_sdk = any((canonicalize_name(Requirement(line).name) == 'workflow-scheduler-task-sdk' for line in data['requirements']))
        if external_sdk:
            data['shared_sdk_package'] = _command([str(python), '-I', '-c', "import importlib.metadata as m; print(m.version('workflow-scheduler-task-sdk'))"], root, timeout).strip()
            data['shared_sdk_sha256'] = data.get('dependency_bundle_sha256', '')
        else:
            data['shared_sdk_sha256'] = sdk_hash
        if data['requirements_source'] in ('auto', 'manual'):
            stage('检查导入模块是否可用')
            modules = [item['module'] for item in data['dependency_report']['modules']]
            # find_spec on a top-level name locates files without importing task or dependency code.
            probe = 'import importlib.util,json; print(json.dumps([m for m in ' + repr(modules) + ' if importlib.util.find_spec(m) is None]))'
            missing = json.loads(_command([str(python), '-I', '-c', probe], root, timeout))
            if missing:
                raise PackageError('安装后仍缺少导入模块：' + '、'.join(missing) + '。导入名可能与包名不同，请在依赖清单中补充正确的包名后重试。')
        marker = {'task_release': version, 'package_sha256': data['checksum'], 'pid': pid, 'shared_sdk_sha256': data['shared_sdk_sha256'], 'shared_sdk_package': data.get('shared_sdk_package', ''), 'dependency_bundle_sha256': data.get('dependency_bundle_sha256', 'stdlib')}
        (root / '.release.json').write_text(json.dumps(marker), encoding='utf-8')
        if os.name != 'nt':
            for path in code.rglob('*'):
                path.chmod(365 if path.is_dir() else 292)
            code.chmod(365)
        data.update(status='ready', prepare_stage='环境检查通过', message='语法与依赖环境检查通过；尚未执行业务代码。', python=env.name + '/' + ('Scripts/python.exe' if os.name == 'nt' else 'bin/python'))
        if release(pid, version).get('prepare_token') == token:
            _write_release(data)
    except Exception as exc:
        logger.exception('package preparation failed %s %s', pid, version)
        try:
            data = release(pid, version)
            if data.get('prepare_token') == token:
                data.update(status='failed', prepare_stage='检查失败', message=str(exc) if isinstance(exc, PackageError) else '准备失败或超时，请检查本地依赖环境后重试。')
                _write_release(data)
        except Exception:
            logger.exception('failed to save package preparation result')
    finally:
        with _prepare_lock:
            if _preparing.get((pid, version)) == token:
                _preparing.pop((pid, version), None)
        _slots.release()


def publish(pid, version, revision, actor, rollback=False, reason='', expected_entry=None):
    from app.bootstrap.core import aps_start
    from app.bootstrap.gitlab_tasks import validate_release

    return release_coordinator.publish(
        pid, version, revision, actor, rollback=rollback, reason=reason, expected_entry=expected_entry,
        validate_source=validate_release, refresh=aps_start,
    )


def _is_preparing(pid, version):
    with _prepare_lock:
        return (pid, version) in _preparing


def recover():
    release_coordinator.recover(is_preparing=_is_preparing)


def overview(pid=None, *, before=None):
    return {**version_registry.overview(pid, before=before), 'limits': limits()}


def _execution_impact(pid):
    """One read-only snapshot. Dispatching requests may already have a run."""
    from app.bootstrap import admission
    try:
        with admission.store() as db:
            rows = db.execute("""
                SELECT status, COUNT(*) FROM work_requests
                WHERE pid=? AND status IN ('pending','dispatching') AND kind<>'direct' GROUP BY status
                UNION ALL
                SELECT status, COUNT(*) FROM wfs_state_journal_journal
                WHERE pid=? AND status IN ('queued','running') GROUP BY status
            """, (pid, pid))
            return dict(pending=0, dispatching=0, queued=0, running=0) | {key: int(count) for key, count in rows}
    except Exception:
        logger.warning('Cannot read release impact for %s', pid, exc_info=True)
        return None


def _dependency_origin(data):
    """A manual edit replaces the plan, never the package's declaration."""
    if not data:
        return None
    if any(item['path'] == 'requirements.txt' for item in data.get('manifest', [])):
        try:
            code = release_dir(data['pid'], data['version']) / 'code'
            if not (code / 'requirements.txt').is_file():
                return None
            return {'source': 'file', 'requirements': _requirements(code)}
        except (OSError, PackageError):
            return None
    report = data.get('dependency_report') or {}
    if 'requirements' in report:
        return {'source': 'auto', 'requirements': report['requirements']}
    return None


def _manual_additions(base):
    if not base or base.get('requirements_source') != 'manual':
        return []
    original = _dependency_origin(base)
    if not original:
        return None
    from packaging.requirements import Requirement, InvalidRequirement
    from packaging.utils import canonicalize_name
    try:
        declared = {canonicalize_name(Requirement(line).name) for line in original['requirements']}
        return [line for line in base['requirements'] if canonicalize_name(Requirement(line).name) not in declared]
    except InvalidRequirement:
        return None

def preview(pid, version, filename=None):
    data = release(pid, version)
    record = task(pid)
    base = release(pid, record['active_version']) if record.get('active_version') else None
    old = {f['path']: f for f in base['manifest']} if base else {}
    new = {f['path']: f for f in data['manifest']}
    changes = [{'path': name, 'kind': 'added' if name not in old else 'deleted' if name not in new else 'modified'} for name in sorted(old.keys() | new.keys()) if old.get(name) != new.get(name)]
    result = {'release': data, 'changes': changes, 'current_revision': record['revision'], 'against_version': record.get('active_version')}
    from app.bootstrap.running_state import runnings
    from app.bootstrap.schedule_config import _load_schedule_record
    config = _load_schedule_record(pid) or {}
    selected = config.get('main_file') or data['main_file']
    result['preflight'] = dict(active_instances=runnings.count(pid), entry=selected, entry_present=selected in new, entry_changed=bool(base and base['main_file'] != data['main_file']), shared_sdk_changed=bool(base and base.get('shared_sdk_sha256') != data.get('shared_sdk_sha256')), shared_sdk_current=(base or {}).get('shared_sdk_sha256', ''), shared_sdk_candidate=data.get('shared_sdk_sha256', ''), dependencies_changed=any((c['path'] in ('requirements.txt', 'requirements.lock', 'pyproject.toml') or c['path'].startswith('wheels/') for c in changes)), environment_ready=data['status'] in ('ready', 'applied'), schedule_enabled=str(config.get('enabled', '')).lower() in ('1', 'true', 'yes', 'on'), current_version=record.get('active_version'), candidate_version=version, business_verified=False)
    result['preflight']['dependencies_changed'] |= (base or {}).get('requirements', []) != data['requirements']
    if base and base['version'] != version:
        result['preflight']['dependencies_changed'] |= base.get('dependency_bundle_sha256') != data.get('dependency_bundle_sha256')
    from app.bootstrap.business_db_policy import inspect_tree as inspect_database_access
    result['preflight']['database_access'] = inspect_database_access(release_dir(pid, version) / 'code')
    if filename is None:
        from app.bootstrap.release_controls import preview as gates
        from app.extensions import scheduler
        next_run = getattr(scheduler.get_job(pid), 'next_run_time', None)
        result['preflight']['execution_counts'] = _execution_impact(pid)
        result['preflight']['dependency_origin'] = _dependency_origin(data)
        result['preflight']['previous_additions'] = _manual_additions(base)
        result['preflight']['next_run_time'] = next_run.strftime('%Y-%m-%d %H:%M:%S') if next_run else ''
        result['gates'] = gates(data, selected)
    if filename is not None:
        if filename not in old and filename not in new:
            raise PackageError('文件不在版本清单中。', 404)

        def contents(item, files):
            if filename not in files or item is None:
                return ''
            if files[filename]['size'] > 256 * 1024:
                raise PackageError('此文件过大，仅提供大小和校验值。')
            path = release_dir(pid, item['version']) / 'code' / filename
            try:
                data = path.read_bytes()
                if b'\x00' in data:
                    raise UnicodeError()
                return data.decode('utf-8-sig')
            except UnicodeError:
                raise PackageError('非 UTF-8 文本，仅提供大小和校验值。')
        try:
            before, after = (contents(base, old), contents(data, new))
            result['diff'] = ''.join(difflib.unified_diff(before.splitlines(True), after.splitlines(True), fromfile='当前/' + filename, tofile='预览/' + filename))[:128000]
            result['content'] = after[:128000]
        except PackageError as exc:
            result['diff'] = str(exc)
            result['content'] = ''
    return result

def download(pid, version):
    data = release(pid, version)
    root = release_dir(pid, version) / 'code'
    if root.is_symlink():
        raise PackageError('版本文件校验失败。', 409)
    resolved_root = root.resolve()
    result = tempfile.SpooledTemporaryFile(max_size=8 * 1024**2, mode='w+b')
    try:
        with zipfile.ZipFile(result, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            for item in data['manifest']:
                path = root / item['path']
                if path.is_symlink() or not path.resolve().is_relative_to(resolved_root):
                    raise PackageError('版本文件校验失败。', 409)
                checksum = hashlib.sha256()
                with path.open('rb') as source:
                    info = zipfile.ZipInfo.from_file(path, item['path'])
                    info.compress_type = zipfile.ZIP_DEFLATED
                    with archive.open(info, 'w') as member:
                        while chunk := source.read(1024 * 1024):
                            checksum.update(chunk)
                            member.write(chunk)
                if checksum.hexdigest() != item['sha256']:
                    raise PackageError('版本文件校验失败。', 409)
        result.seek(0)
        return result
    except OSError as exc:
        result.close()
        raise PackageError('无法读取或打包版本文件。', 409) from exc
    except BaseException:
        result.close()
        raise
