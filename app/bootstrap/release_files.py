"""Validated paths and deterministic file manifests shared by preparation and activation."""
import ast
import hashlib
import json
import os
from pathlib import Path
import re
import stat

from app.bootstrap.global_vars import DATA_DIR
from app.shared.errors import PackageError

IDENTIFIER = re.compile('^[A-Za-z0-9][A-Za-z0-9_-]{0,199}$')
VERSION = re.compile('^[a-f0-9]{32}$')


def limits():
    return {
        'upload_bytes': int(os.environ.get('WFS_PACKAGE_UPLOAD_MB', '64')) * 1024 ** 2,
        'expanded_bytes': int(os.environ.get('WFS_PACKAGE_EXPANDED_MB', '256')) * 1024 ** 2,
        'files': int(os.environ.get('WFS_PACKAGE_MAX_FILES', '2000')),
    }


def storage_root():
    root = Path(os.environ.get('WFS_TASK_RELEASE_DIR', str(Path(DATA_DIR) / 'task-packages'))).resolve()
    if os.name == 'nt' and (not str(root).startswith('\\\\?\\')):
        value = str(root)
        root = Path('\\\\?\\UNC\\' + value[2:] if value.startswith('\\\\') else '\\\\?\\' + value)
    return root


def release_dir(pid, version):
    return checked_release_dir(storage_root(), pid, version)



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



def checked_release_dir(root, pid, version, *, catalog=False):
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


def manifest(code):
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


def checksum(manifest):
    return hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()
