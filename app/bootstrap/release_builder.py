"""Create immutable release candidates from uploaded archives or existing source trees."""
import io
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import tempfile
import unicodedata
import uuid
import zipfile

from app.bootstrap import version_registry
from app.bootstrap.release_files import checksum, limits, manifest as build_manifest, release_dir, storage_root
from app.bootstrap.timebase import business_now
from app.shared.errors import PackageError

EXCLUDED = {'.git', '.venv', '__pycache__', '.env', '.wfs-task.json'}


def validate_name(value, label):
    if not isinstance(value, str) or not re.fullmatch('[\\w-]{1,80}', value, re.UNICODE) or value.startswith('_'):
        raise PackageError(label + '只能使用文字、数字、下划线或连字符，最多 80 个字符。')
    return value


def validate_path(name):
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
                name = validate_path(member.filename)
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


def requirements_from_file(code):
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


def dependency_plan(data, code, *, sdk=None):
    from app.bootstrap.task_dependencies import inspect
    try:
        data['dependency_report'] = inspect(code, data['main_file'], sdk=sdk)
    except ValueError as exc:
        raise PackageError(str(exc)) from exc
    source = data.get('requirements_source')
    if source != 'manual':
        source = 'file' if (code / 'requirements.txt').exists() else 'auto'
        data['requirements'] = requirements_from_file(code) if source == 'file' else data['dependency_report']['requirements']
    data['requirements_source'] = source


def select_entry(manifest, selected=''):
    candidates = [f['path'] for f in manifest if f['path'].endswith('.py')]
    if not candidates:
        raise PackageError('任务包中至少需要一个 Python 入口文件。')
    entry = selected or ('main.py' if 'main.py' in candidates else candidates[0] if len(candidates) == 1 else '')
    if entry and entry not in candidates:
        raise PackageError('所选 Python 入口不在任务包中。')
    return entry


def create(record, blob=None, source=None, entry='', actor='admin', note='', archive_layout='auto'):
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
                validate_path(relative.as_posix())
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
        manifest = build_manifest(code)
        from app.bootstrap.business_db_policy import enforce as enforce_database_access
        try:
            database_access = enforce_database_access(code)
        except ValueError as exc:
            raise PackageError(str(exc)) from exc
        requirements = requirements_from_file(code)
        selected = select_entry(manifest, entry)
        data = dict(pid=record['pid'], version=version, created_at=str(business_now()), actor=actor,
                    note=str(note)[:1000], status='staged', message='', main_file=selected,
                    manifest=manifest, checksum=checksum(manifest), requirements=requirements,
                    base_version=record.get('active_version'), base_revision=record['revision'],
                    archive_layout=archive_layout, database_access=database_access)
        dependency_plan(data, code)
        # 目录就绪后才登记版本；登记失败仍清理这个新版本，不触碰旧版本目录。
        temporary.rename(destination)
        version_registry.write_release(data, insert=True)
        return data
    except Exception:
        for path in (temporary, destination):
            if path.exists():
                path.resolve().relative_to(storage_root())
                shutil.rmtree(path)
        raise
