"""Versioned task packages. Published code and environments are never overwritten.

The database is the registry; disk holds releases, independently of platform Git.
Activation has a durable intent and a scheduler acknowledgement. An interrupted
intent is conservatively rolled back during scheduler startup.
"""
from app.bootstrap import coordination
from app.bootstrap.timebase import business_now
import ast
import difflib
import hashlib
import io
import json
import logging
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import unicodedata
import uuid
import zipfile
from app.bootstrap.database import GaussDB
from app.bootstrap.global_vars import DATA_DIR
from app.bootstrap.release_controls import effective_entry
from app.shared.errors import PackageError

logger = logging.getLogger(__name__)
IDENTIFIER = re.compile('^[A-Za-z0-9][A-Za-z0-9_-]{0,199}$')
VERSION = re.compile('^[a-f0-9]{32}$')
EXCLUDED = {'.git', '.venv', '__pycache__', '.env', '.wfs-task.json'}
_preparing = {}
_prepare_lock = threading.Lock()
_slots = threading.BoundedSemaphore(2)


def limits():
    return {'upload_bytes': int(os.environ.get('WFS_PACKAGE_UPLOAD_MB', '64')) * 1024 ** 2, 'expanded_bytes': int(os.environ.get('WFS_PACKAGE_EXPANDED_MB', '256')) * 1024 ** 2, 'files': int(os.environ.get('WFS_PACKAGE_MAX_FILES', '2000'))}

def storage_root():
    root = Path(os.environ.get('WFS_TASK_RELEASE_DIR', str(Path(DATA_DIR) / 'task-packages'))).resolve()
    if os.name == 'nt' and (not str(root).startswith('\\\\?\\')):
        value = str(root)
        root = Path('\\\\?\\UNC\\' + value[2:] if value.startswith('\\\\') else '\\\\?\\' + value)
    return root

def release_dir(pid, version):
    return _release_dir(storage_root(), pid, version)


def _plain_directory(path):
    """Only ordinary directories can extend an already canonical package root."""
    try:
        info = path.lstat()
    except (FileNotFoundError, NotADirectoryError):
        return False
    if stat.S_ISLNK(info.st_mode):
        raise PackageError('版本目录不能使用符号链接。', 403)
    return stat.S_ISDIR(info.st_mode) and not (
        getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _release_dir(root, pid, version, *, catalog=False):
    if not isinstance(pid, str) or not isinstance(version, str) or (not IDENTIFIER.fullmatch(pid)) or (not VERSION.fullmatch(version)):
        raise PackageError('任务或版本编号无效。')
    path = root / pid / 'releases' / version
    # Root is resolved and both components are strict identifiers. Check every
    # level (including below a junction), even when one needs full resolution.
    plain = catalog
    for current in (path.parent.parent, path.parent, path):
        if plain:
            plain = _plain_directory(current)
        elif current.is_symlink():
            raise PackageError('版本目录不能使用符号链接。', 403)
    if not plain:
        path.resolve().relative_to(root)
    return path

def registry():
    with GaussDB() as db:
        return _registry(db)


def _registry(db):
    return {row['pid']: {**json.loads(row['payload']), 'revision': int(row['revision'])} for row in db.execute_query_sql('SELECT pid,revision,payload FROM wfs_package_tasks', return_json=True)}

def task(pid):
    with GaussDB() as db:
        rows = db.execute_query_sql('SELECT revision,payload FROM wfs_package_tasks WHERE pid=?', params=(pid,), return_json=True)
    if not rows:
        raise PackageError('任务尚未纳入版本管理。', 404)
    return {**json.loads(rows[0]['payload']), 'revision': int(rows[0]['revision'])}

def release(pid, version):
    release_dir(pid, version)
    with GaussDB() as db:
        rows = db.execute_query_sql('SELECT payload FROM wfs_task_releases WHERE pid=? AND version=?', params=(pid, version))
    if not rows:
        raise PackageError('版本不存在。', 404)
    return json.loads(rows[0][0])


def release_records(pairs):
    if not pairs:
        return {}
    with GaussDB() as db:
        return _release_records(db, pairs)


def _release_records(db, pairs):
    releases = {}
    for offset in range(0, len(pairs), 100):
        batch = pairs[offset:offset + 100]
        where = ' OR '.join('(pid=? AND version=?)' for _ in batch)
        params = tuple(value for pair in batch for value in pair)
        rows = db.execute_query_sql('SELECT pid,version,payload FROM wfs_task_releases WHERE ' + where, params=params)
        releases.update({(pid, version): json.loads(payload) for pid, version, payload in rows})
    return releases

def _write_task(record, expected=None):
    """CAS protects registry writes across processes as well as API requests."""
    with GaussDB() as db:
        db.begin_transaction()
        try:
            db.execute_sql('LOCK TABLE wfs_package_tasks IN EXCLUSIVE MODE')
            rows = db.execute_query_sql('SELECT revision,payload FROM wfs_package_tasks WHERE pid=?', params=(record['pid'],))
            revision = int(rows[0][0]) if rows else 0
            if expected is not None and revision != expected:
                raise PackageError('任务版本已发生变化，请刷新后重新预览。', 409)
            data = {**record, 'revision': revision + 1}
            if rows:
                # 说明在独立修订号下编辑；发布、恢复和回收任务都会带入旧的注册表快照。
                # 持锁后保留最新说明，避免这些操作回退已经保存的人工作品或首次 AI 填写。
                saved_description = json.loads(rows[0][1]).get('task_description')
                if saved_description:
                    data['task_description'] = saved_description
                db.execute_sql('UPDATE wfs_package_tasks SET revision=?,payload=? WHERE pid=?', params=(data['revision'], json.dumps(data, ensure_ascii=False), data['pid']))
            else:
                db.execute_sql('INSERT INTO wfs_package_tasks(pid,revision,payload) VALUES(?,?,?)', params=(data['pid'], data['revision'], json.dumps(data, ensure_ascii=False)))
            db.set_commit()
        except Exception:
            db.set_rollback()
            raise
    from app.bootstrap.task_loader import invalidate_task_cache
    invalidate_task_cache()
    return data

def _write_release(record, insert=False):
    with GaussDB() as db:
        if insert:
            db.execute_sql('INSERT INTO wfs_task_releases(pid,version,created_at,payload) VALUES(?,?,?,?)', params=(record['pid'], record['version'], record['created_at'], json.dumps(record, ensure_ascii=False)))
        else:
            db.execute_sql('UPDATE wfs_task_releases SET payload=? WHERE pid=? AND version=?', params=(json.dumps(record, ensure_ascii=False), record['pid'], record['version']))
    return record

def _name(value, label):
    if not isinstance(value, str) or not re.fullmatch('[\\w-]{1,80}', value, re.UNICODE) or value.startswith('_'):
        raise PackageError(label + '只能使用文字、数字、下划线或连字符，最多 80 个字符。')
    return value

def _path(name):
    if not isinstance(name, str) or len(name) > 512 or any((c in name for c in ('\\', ':', '\x00'))):
        raise PackageError('压缩包包含无效文件路径。')
    parts = name.rstrip('/').split('/')
    if PurePosixPath(name).is_absolute() or len(parts) > 32 or any((p in ('', '.', '..') for p in parts)):
        raise PackageError('压缩包不能包含绝对路径或上级目录。')
    for part in parts:
        if part.endswith((' ', '.')) or re.fullmatch('(?i)(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\\..*)?', part):
            raise PackageError('压缩包包含系统保留文件名。')
        if any((ord(char) < 32 or char in '<>"|?*' for char in part)):
            raise PackageError('压缩包包含无效文件名。')
    if any((p.casefold() in EXCLUDED or p.casefold().startswith('.env.') for p in parts)):
        raise PackageError('请移除 .git、.venv、缓存、身份文件和本地 .env 配置后上传。')
    return '/'.join((unicodedata.normalize('NFC', p) for p in parts))

def _unpack(blob, code, entry='', archive_layout='auto'):
    bound = limits()
    if len(blob) > bound['upload_bytes']:
        raise PackageError('任务包超过上传大小限制。', 413)
    try:
        with zipfile.ZipFile(io.BytesIO(blob)) as archive:
            entries = archive.infolist()
            if len(entries) > bound['files'] * 2 or sum((e.file_size for e in entries)) > bound['expanded_bytes']:
                raise PackageError('解压大小或文件数超过限制。', 413)
            files = []
            seen = set()
            for member in entries:
                name = _path(member.filename)
                key = name.casefold()
                mode = member.external_attr >> 16
                if member.flag_bits & 1 or stat.S_ISLNK(mode) or stat.S_IFMT(mode) not in (0, stat.S_IFREG, stat.S_IFDIR):
                    raise PackageError('压缩包不能包含加密文件、符号链接或特殊文件。')
                if key in seen:
                    raise PackageError('压缩包包含重复文件路径。')
                seen.add(key)
                if not member.is_dir():
                    files.append((member, name))
            if not files or len(files) > bound['files']:
                raise PackageError('任务包为空或文件数超过限制。')
            prefix = files[0][1].split('/')[0]
            common_wrapper = all(('/' in name and name.split('/')[0] == prefix for _, name in files))
            if archive_layout == 'strip' and (not common_wrapper):
                raise PackageError('移除外层目录需要全部文件位于同一个外层目录中。')
            names = {name for _, name in files}
            strip = archive_layout == 'strip' or (archive_layout == 'auto' and common_wrapper and (entry not in names) and (prefix + '/__init__.py' not in names))
            total = 0
            for entry, name in files:
                name = name.split('/', 1)[1] if strip else name
                destination = code / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(entry) as source, destination.open('xb') as output:
                    while (chunk := source.read(65536)):
                        total += len(chunk)
                        if total > bound['expanded_bytes']:
                            raise PackageError('解压大小超过限制。', 413)
                        output.write(chunk)
    except PackageError:
        raise
    except (zipfile.BadZipFile, OSError, RuntimeError, EOFError) as exc:
        raise PackageError('无法读取 ZIP，可能损坏或存在文件与目录冲突。') from exc

def _manifest(code):
    result = []
    total = 0
    for path in sorted(code.rglob('*')):
        if path.is_symlink():
            raise PackageError('任务代码不能包含符号链接。')
        if not path.is_file():
            continue
        size = path.stat().st_size
        total += size
        if len(result) >= limits()['files'] or total > limits()['expanded_bytes']:
            raise PackageError('文件数或大小超过限制。')
        if path.suffix == '.py' and size > 2 * 1024 ** 2:
            raise PackageError('单个 Python 文件不能超过 2 MiB。')
        digest = hashlib.sha256()
        with path.open('rb') as stream:
            while (chunk := stream.read(1024 * 1024)):
                digest.update(chunk)
        if path.suffix == '.py':
            try:
                ast.parse(path.read_bytes(), filename=str(path.relative_to(code)))
            except (SyntaxError, ValueError) as exc:
                raise PackageError('Python 语法检查失败：' + str(exc)) from exc
        result.append({'path': path.relative_to(code).as_posix(), 'size': size, 'sha256': digest.hexdigest()})
    if not result or len(result) > limits()['files'] or sum((item['size'] for item in result)) > limits()['expanded_bytes']:
        raise PackageError('文件数或大小超过限制。')
    return result

def _requirements(code):
    from app.bootstrap.task_dependencies import parse_requirements
    path = code / 'requirements.txt'
    if not path.exists():
        if any(code.rglob('requirements.txt')):
            raise PackageError('检测到子目录 requirements.txt，请将本任务依赖合并到任务包根目录。')
        return []
    if path.stat().st_size > 65536:
        raise PackageError('requirements.txt 太大。')
    try:
        content = path.read_text(encoding='utf-8-sig')
    except UnicodeError as exc:
        raise PackageError('requirements.txt 必须使用 UTF-8。') from exc
    try:
        return parse_requirements(content)
    except ValueError as exc:
        raise PackageError(str(exc)) from exc

def _dependency_plan(data, code, *, sdk=None):
    from app.bootstrap.task_dependencies import inspect
    try:
        data['dependency_report'] = inspect(code, data['main_file'], sdk=sdk)
    except ValueError as exc:
        raise PackageError(str(exc)) from exc
    source = data.get('requirements_source')
    if source != 'manual':
        source = 'file' if (code / 'requirements.txt').exists() else 'auto'
        data['requirements'] = _requirements(code) if source == 'file' else data['dependency_report']['requirements']
    data['requirements_source'] = source

def _checksum(manifest):
    return hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()

def _entry(manifest, selected=''):
    candidates = [f['path'] for f in manifest if f['path'].endswith('.py')]
    if not candidates:
        raise PackageError('任务包中至少需要一个 Python 入口文件。')
    entry = selected or ('main.py' if 'main.py' in candidates else candidates[0] if len(candidates) == 1 else '')
    if entry and entry not in candidates:
        raise PackageError('所选 Python 入口不在任务包中。')
    return entry

def _create(record, blob=None, source=None, entry='', actor='admin', note='', archive_layout='auto'):
    """在临时目录校验代码并建立新版本；不原地覆盖已发布版本的代码或环境。"""
    if archive_layout not in ('auto', 'preserve', 'strip'):
        raise PackageError('请选择有效的目录处理方式。')
    version = uuid.uuid4().hex
    destination = release_dir(record['pid'], version)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix='.upload-', dir=destination.parent))
    try:
        code = temporary / 'code'
        code.mkdir()
        if source is not None:
            count = total = 0

            def files():
                for directory, children, names in os.walk(source, followlinks=False):
                    children[:] = [name for name in children if name.casefold() not in EXCLUDED and (not name.casefold().startswith('.env.'))]
                    for name in children:
                        if (Path(directory) / name).is_symlink():
                            raise PackageError('现有任务包含符号链接目录，请先清理后导入。')
                    for name in names:
                        yield (Path(directory) / name)
            for path in files():
                relative = path.relative_to(source)
                if any((p.casefold() in EXCLUDED or p.casefold().startswith('.env.') for p in relative.parts)):
                    continue
                _path(relative.as_posix())
                if path.is_symlink():
                    raise PackageError('现有任务包含符号链接，请先清理后导入。')
                if not path.is_file():
                    raise PackageError('现有任务包含特殊文件，请先清理后导入。')
                if path.is_file():
                    count += 1
                    total += path.stat().st_size
                    if count > limits()['files'] or total > limits()['expanded_bytes']:
                        raise PackageError('现有任务超过大小限制。')
                    output = code / relative
                    output.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(path, output)
        else:
            _unpack(blob, code, entry, archive_layout)
        manifest = _manifest(code)
        from app.bootstrap.business_db_policy import enforce as enforce_database_access
        try:
            database_access = enforce_database_access(code)
        except ValueError as exc:
            raise PackageError(str(exc)) from exc
        requirements = _requirements(code)
        selected = _entry(manifest, entry)
        data = {'pid': record['pid'], 'version': version, 'created_at': str(business_now()), 'actor': actor, 'note': str(note)[:1000], 'status': 'staged', 'message': '', 'main_file': selected, 'manifest': manifest, 'checksum': _checksum(manifest), 'requirements': requirements, 'base_version': record.get('active_version'), 'base_revision': record['revision'], 'archive_layout': archive_layout, 'database_access': database_access}
        _dependency_plan(data, code)
        # 目录就绪后才登记版本；登记失败仍清理这个新版本，不触碰旧版本目录。
        temporary.rename(destination)
        _write_release(data, insert=True)
        return data
    except Exception:
        for path in (temporary, destination):
            if path.exists():
                path.resolve().relative_to(storage_root())
                shutil.rmtree(path)
        raise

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
                with GaussDB() as db:
                    db.execute_sql('DELETE FROM wfs_task_releases WHERE pid=? AND version=?', params=(data['pid'], data['version']))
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
    if not isinstance(reason, str) or len(reason) > 500:
        raise PackageError('发布说明最多 500 字。')
    from app.bootstrap.core import aps_start
    from app.bootstrap.schedule_config import load_schedule
    if not rollback:
        from app.bootstrap.gitlab_tasks import validate_release
        validate_release(release(pid, version))
    from app.bootstrap.release_controls import enforce, recheck
    from app.bootstrap import admission
    receipt = enforce(release(pid, version))
    with coordination.configuration_lock:
        record, data = (task(pid), release(pid, version))
        if record['revision'] != revision or record.get('deleted_at') or record.get('pending'):
            raise PackageError('任务状态已变化，请刷新后重新发布。', 409)
        if data['status'] not in ('ready', 'applied'):
            raise PackageError('此版本还未通过环境检查。', 409)
        if rollback and (not data.get('published_at')):
            raise PackageError('只能回滚到曾成功发布过的版本。', 409)
        if not rollback and data.get('base_version') != record.get('active_version'):
            raise PackageError('预览后当前版本发生变化，请重新上传以核对差异，或选择已发布版本回滚。', 409)
        if record.get('active_version') == version:
            with admission.lock:
                recheck(receipt)
            return record
        selected = effective_entry(data)
        if ((receipt.get('require_trial') and receipt['trial_entry'] != selected)
                or (expected_entry is not None and expected_entry != selected)):
            raise PackageError('调度入口已变化，请刷新预览后重新确认。', 409)
        if selected not in {f['path'] for f in data['manifest'] if f['path'].endswith('.py')}:
            raise PackageError('任务包缺少当前调度配置使用的入口文件，请保留入口后重新上传。', 409)
        root = release_dir(pid, version)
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
        if _checksum(_manifest(root / 'code')) != data['checksum'] or not (root / data['python']).is_file():
            raise PackageError('版本文件或环境校验失败，请重新准备或上传。', 409)
        # 数据库指针和内存调度器无法共享事务：先持久化 previous/pending，
        # 再请调度器确认。确认前进程中断时，启动恢复根据意图回到旧版本。
        previous = {**record}
        record['pending'] = {'previous': previous, 'version': version, 'actor': actor}
        record['active_version'] = version
        if data.get('git_source'):
            record['git_source'] = data['git_source']
            record['task_name'] = data.get('task_name') or record['task_name']
            record['git_defaults'] = dict(main_file=data['main_file'], task_name=record['task_name'])
            record.update(group_name=data['git_source']['group_name'], folder_name=data['git_source']['folder_name'])
        elif record.get('git_source'):
            record['git_source'] = {**record['git_source'], 'sha': '', 'fingerprint': ''}
        # Keep files stable under the configuration lock during verification.
        # Take the admission lock only when the validated release is committed.
        with admission.lock:
            recheck(receipt)
            record = _write_task(record, expected=revision)
            try:
                aps_start(task_pid=pid, action='refresh')
                # 只有调度器刷新成功才能清除 pending，清除结果随后也必须持久化。
                record.pop('pending', None)
                record['last_published_at'] = str(business_now())
                record['last_published_by'] = actor
                if not previous.get('active_version'):
                    record['generate_initial_description'] = True
                data.update(status='applied', message='调度器已确认此版本。', published_at=record['last_published_at'], published_by=actor, publish_reason=reason.strip())
                try:
                    data['schedule_snapshot'] = load_schedule(pid)
                except ValueError:
                    data['schedule_snapshot'] = None
                _write_release(data)
                record = _write_task(record, expected=record['revision'])
            except Exception as exc:
                _write_task(previous, expected=record['revision'])
                try:
                    if previous.get('active_version'):
                        aps_start(task_pid=pid, action='refresh')
                    else:
                        from app.extensions import scheduler
                        if scheduler.get_job(pid):
                            scheduler.remove_job(pid)
                except Exception:
                    logger.exception('old package scheduler restoration failed %s', pid)
                data.update(status='ready', message='激活失败，已恢复上一版本；请检查配置后重试。')
                _write_release(data)
                raise PackageError('发布失败，上一版本仍保留：' + str(exc), 409) from exc
        return record

def recycle(pid, revision, actor, restore=False):
    from app.bootstrap.schedule_config import disable_saved_schedule_for_recycle
    from app.extensions import scheduler
    with coordination.configuration_lock:
        record = task(pid)
        if record['revision'] != revision or record.get('pending'):
            raise PackageError('任务状态已变化，请刷新重试。', 409)
        if bool(record.get('deleted_at')) != bool(restore):
            raise PackageError('任务已删除或已恢复，请刷新。', 409)
        if not restore:
            disable_saved_schedule_for_recycle(pid, actor=actor)
            if scheduler.get_job(pid):
                scheduler.remove_job(pid)
            record.update(deleted_at=str(business_now()), deleted_by=actor)
        else:
            disable_saved_schedule_for_recycle(pid, actor=actor)
            if scheduler.get_job(pid):
                scheduler.remove_job(pid)
            record.update(deleted_at=None, restored_by=actor)
        record = _write_task(record, expected=revision)
        return record

def recover():
    """Run only on scheduler bootstrap, never from API reads."""
    for pid, record in registry().items():
        if record.get('pending'):
            intent = record['pending']
            _write_task(intent['previous'], expected=record['revision'])
            data = release(pid, intent['version'])
            data.update(status='ready', message='上次发布中断，已恢复之前版本，请重新确认发布。')
            _write_release(data)
        with GaussDB() as db:
            rows = db.execute_query_sql('SELECT payload FROM wfs_task_releases WHERE pid=?', params=(pid,))
        for row in rows:
            data = json.loads(row[0])
            with _prepare_lock:
                active = (pid, data['version']) in _preparing
            if data['status'] == 'preparing' and (not active):
                data = release(pid, data['version'])
                if data['status'] == 'preparing':
                    data.update(status='failed', message='服务重启中断了依赖准备，可重新检查。')
                    _write_release(data)

def discovery(records_by_pid=None, *, defer_entry=False):
    """只发现注册表中的已激活版本，草稿和准备中的版本不会进入调度列表。"""
    from app.bootstrap.task_loader import _record_maps, load_task_spec
    # One lease for the three read phases. Release it before touching the filesystem.
    with GaussDB() as db:
        if records_by_pid is None:
            records_by_pid = _record_maps(db)
        managed = _registry(db)
        active = [(pid, r['active_version']) for pid, r in managed.items()
                  if r.get('active_version') and not r.get('deleted_at')]
        releases = _release_records(db, active)
    storage = storage_root()
    result = []
    for pid, record in managed.items():
        if record.get('deleted_at') or not record.get('active_version'):
            continue
        data = releases.get((pid, record['active_version']))
        if data is None:
            raise RuntimeError('Active task release is missing: ' + pid)
        root = _release_dir(storage, pid, data['version'], catalog=True)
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

def overview(pid=None, *, before=None):
    if before and (not pid or not VERSION.fullmatch(before)):
        raise PackageError('无效的版本分页标识。')
    query = """SELECT t.revision, t.payload, c.task_name
               FROM wfs_package_tasks t LEFT JOIN wfs_task_config c ON c.pid=t.pid"""
    with GaussDB() as db:
        rows = db.execute_query_sql(query + (' WHERE t.pid=?' if pid else ''), params=(pid,) if pid else None)
        tasks = []
        for revision, payload, configured_name in rows:
            record = json.loads(payload)
            record['revision'] = int(revision)
            record['task_name'] = configured_name or record['task_name']
            tasks.append(record)
        if not pid:
            return {'tasks': tasks, 'limits': limits()}
        if not tasks:
            raise PackageError('任务尚未纳入版本管理。', 404)
        # The immutable version is the cursor. Resolve its timestamp on the server
        # so ties and the database's timestamp precision survive the round trip.
        sql = 'SELECT payload FROM wfs_task_releases WHERE pid=?'
        params = (pid,)
        if before:
            anchor = db.execute_query_sql('SELECT created_at FROM wfs_task_releases WHERE pid=? AND version=?',
                                          params=(pid, before))
            if not anchor:
                raise PackageError('分页起点已失效，请刷新版本列表。', 409)
            created = anchor[0][0]
            sql += ' AND (created_at < ? OR (created_at = ? AND version < ?))'
            params += (created, created, before)
        rows = db.execute_query_sql(sql + ' ORDER BY created_at DESC, version DESC LIMIT 51', params=params)
    versions = [json.loads(row[0]) for row in rows[:50]]
    for data in versions:
        data['file_count'] = len(data.pop('manifest', []))
    return {'task': tasks[0], 'versions': versions, 'limits': limits(),
            'next_cursor': versions[-1]['version'] if len(rows) > 50 else None}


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
