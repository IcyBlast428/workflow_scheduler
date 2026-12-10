"""Content-addressed, portable task releases for HTTPS distribution."""
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import uuid
import zipfile
from pathlib import Path
from urllib.parse import urlsplit

import requests

from app.bootstrap.task_packages import PackageError, _path, limits


def digest(value):
    return hashlib.sha256(value).hexdigest()


def file_digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def runtime():
    image = os.environ.get('WFS_CLUSTER_RUNTIME_ID', '')
    if not re.fullmatch(r'sha256:[a-f0-9]{64}', image):
        raise PackageError('请配置任务执行镜像的固定 SHA-256 摘要。', 503)
    return [image, sys.implementation.cache_tag, platform.system(), platform.machine().lower()]


def _file(root, name):
    path = root / _path(name)
    path.resolve().relative_to(root.resolve())
    if path.is_symlink() or any(p.is_symlink() for p in path.parents if p != root and root in p.parents):
        raise PackageError('执行包包含链接文件。')
    return path


def build(root, data, destination):
    """Return the digest of the manifest, itself binding all payload bytes."""
    files = {}
    if data.get('requirements') and not data.get('dependency_bundle_sha256'):
        raise PackageError('历史版本缺少可复现的依赖包，请先重新准备版本。', 409)
    marker = json.loads(_file(root, '.release.json').read_text(encoding='utf-8'))
    if (marker.get('pid'), marker.get('task_release'), marker.get('package_sha256')) != (
            data['pid'], data['version'], data['checksum']):
        raise PackageError('本地执行包与版本记录不匹配。', 409)

    def add(name, source, expected=None):
        checked = _file(root, source.relative_to(root).as_posix())
        if not checked.is_file():
            raise PackageError('执行包文件不存在。', 409)
        checksum = file_digest(checked)
        if expected is not None and checksum != expected:
            raise PackageError('执行包文件摘要与发布记录不同。', 409)
        files[name] = (checked, checksum)

    for item in data['manifest']:
        name = 'code/' + item['path']
        add(name, root / name, item['sha256'])
    if data.get('shared_sdk_package'):
        sdk = []
    else:
        sdk_file = root / 'shared-sdk' / 'manifest.json'
        sdk = json.loads(sdk_file.read_text(encoding='utf-8'))
        if digest(json.dumps(sdk).encode()) != data['shared_sdk_sha256']:
            raise PackageError('公共 SDK 清单与发布记录不同。', 409)
        add('shared-sdk/manifest.json', sdk_file)
    for path, checksum in sdk:
        name = 'shared-sdk/app/' + path
        add(name, root / name, checksum)
    if data.get('dependency_bundle_sha256'):
        info = json.loads((root / 'dependency-bundle.json').read_text(encoding='utf-8'))
        if digest(json.dumps(info, sort_keys=True).encode()) != data['dependency_bundle_sha256']:
            raise PackageError('依赖清单与发布记录不同。', 409)
        for wheel in info['wheels']:
            name = wheel['file']
            if Path(name).name != name or not name.endswith('.whl'):
                raise PackageError('依赖文件名无效。')
            add('wheelhouse/' + name, root / info['directory'] / name, wheel['sha256'])
        for name in ('dependencies.reproducible.txt', 'dependencies.lock.txt', 'dependencies.requested.txt', 'dependency-bundle.json'):
            add(name, root / name)
    add('.release.json', root / '.release.json')
    manifest = {'format': 1, 'pid': data['pid'], 'version': data['version'], 'runtime': runtime(),
                'files': {name: checksum for name, (_, checksum) in files.items()}}
    raw = json.dumps(manifest, sort_keys=True, separators=(',', ':')).encode()
    with zipfile.ZipFile(destination, 'w', zipfile.ZIP_DEFLATED, compresslevel=2) as archive:
        archive.writestr('cluster-manifest.json', raw)
        for name, (source, _) in files.items():
            archive.write(source, name)
    return digest(raw)


def _url(checksum):
    base = os.environ.get('WFS_CLUSTER_RELEASE_BASE_URL', '').rstrip('/')
    parsed = urlsplit(base)
    if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise PackageError('请设置受信任的 HTTPS 执行包仓库地址。', 503)
    if not re.fullmatch(r'[a-f0-9]{64}', checksum):
        raise PackageError('执行包摘要无效。')
    return f'{base}/{checksum}/release.zip'


def _request(method, checksum, **kwargs):
    # Registry credentials stay within this origin, even on HTTP redirections.
    token = os.environ.get('WFS_CLUSTER_REGISTRY_TOKEN', '')
    try:
        return requests.request(method, _url(checksum), headers={'DEPLOY-TOKEN': token} if token else {},
                                verify=os.environ.get('WFS_CLUSTER_CA') or True, allow_redirects=False,
                                timeout=(5, 120), **kwargs)
    except requests.RequestException as exc:
        raise PackageError('执行包仓库暂时不可达。', 503) from exc


def upload(root, data):
    with tempfile.TemporaryFile() as stream:
        checksum = build(root, data, stream)
        stream.seek(0)
        with _request('PUT', checksum, data=stream) as response:
            if response.status_code not in (200, 201, 204, 400, 409):
                raise PackageError('执行包写入仓库失败。', 503)
            duplicate = response.status_code in (400, 409)
        # Idempotent upload to a registry that disallows duplicate versions.
        if duplicate:
            with tempfile.TemporaryDirectory() as check:
                download(checksum, Path(check) / 'release.zip')
                with zipfile.ZipFile(Path(check) / 'release.zip') as archive:
                    _, manifest = _read_manifest(archive, checksum)
                    for name, expected in manifest['files'].items():
                        with archive.open(name) as member:
                            if hashlib.file_digest(member, 'sha256').hexdigest() != expected:
                                raise PackageError('仓库中的执行包文件与发布清单不符。', 503)
    return checksum


def download(checksum, path):
    maximum = max_size()
    with _request('GET', checksum, stream=True) as response:
        if response.status_code != 200:
            raise PackageError('无法读取已发布的执行包。', 503)
        size = 0
        with path.open('xb') as output:
            for chunk in response.iter_content(256 * 1024):
                size += len(chunk)
                if size > maximum:
                    raise PackageError('执行包过大。', 413)
                output.write(chunk)


def max_size():
    return limits()['expanded_bytes'] * 3 + 32 * 1024 * 1024


def _read_manifest(archive, expected):
    entries = archive.infolist()
    if len(entries) > 2 * limits()['files'] + 1500 or sum(i.file_size for i in entries) > max_size():
        raise PackageError('执行包超出容量限制。')
    info = archive.getinfo('cluster-manifest.json')
    if info.file_size > 4 * 1024 * 1024:
        raise PackageError('执行包清单过大。')
    raw = archive.read(info)
    if digest(raw) != expected:
        raise PackageError('执行包摘要不匹配。')
    manifest = json.loads(raw)
    if manifest['format'] != 1 or manifest['runtime'] != runtime():
        raise PackageError('节点运行环境与执行包不匹配。')
    names = list(manifest['files'])
    if len({n.casefold() for n in names}) != len(names) or len(entries) != len(names) + 1 or set(archive.namelist()) != set(names) | {'cluster-manifest.json'}:
        raise PackageError('执行包文件清单不完整。')
    for name in names:
        if _path(name) != name or not (name.startswith(('code/', 'shared-sdk/', 'wheelhouse/')) or name in
                ('.release.json', 'dependencies.reproducible.txt', 'dependencies.lock.txt', 'dependencies.requested.txt', 'dependency-bundle.json')):
            raise PackageError('执行包文件名无效。')
    return raw, manifest


def _interpreter(root):
    return root / 'environment' / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')


def _environment_hash(root):
    env = root / 'environment'
    state = hashlib.sha256()
    for path in sorted(env.rglob('*')):
        relative = path.relative_to(env).as_posix()
        if path.is_symlink():
            checksum = 'link:' + os.readlink(path)
        elif path.is_file():
            checksum = file_digest(path)
        elif path.is_dir():
            continue
        else:
            raise ValueError('节点解释器目录包含特殊文件。')
        state.update(json.dumps([relative, path.lstat().st_mode, checksum]).encode())
    return state.hexdigest()


def verify_cached(root, expected):
    root = Path(root)
    try:
        raw = (root / 'cluster-manifest.json').read_bytes()
        if root.is_symlink() or digest(raw) != expected or not _interpreter(root).is_file():
            return False
        manifest = json.loads(raw)
        if manifest['runtime'] != runtime():
            return False
        for name, checksum in manifest['files'].items():
            if file_digest(_file(root, name)) != checksum:
                return False
        # Extra Python modules in the task or SDK can change import resolution.
        for area in ('code', 'shared-sdk'):
            for path in (root / area).rglob('*'):
                if path.is_symlink() or (path.is_file() and path.relative_to(root).as_posix() not in manifest['files']):
                    return False
        if _environment_hash(root) != (root / 'cluster-environment.sha256').read_text(encoding='ascii'):
            return False
        return True
    except (OSError, ValueError, KeyError, TypeError):
        return False


def _install(root, envpath):
    clean = {key: value for key, value in os.environ.items()
             if key in ('PATH', 'HOME', 'TMP', 'TEMP', 'TMPDIR', 'SYSTEMROOT', 'SystemRoot', 'WINDIR', 'USERPROFILE',
                        'LANG', 'LC_ALL', 'COMSPEC', 'PATHEXT')}
    clean.update(PIP_CONFIG_FILE=os.devnull, NETRC=os.devnull, PYTHONDONTWRITEBYTECODE='1')
    subprocess.run([sys.executable, '-I', '-m', 'venv', '--without-pip', str(envpath)],
                   env=clean, check=True, timeout=180, stdout=subprocess.DEVNULL)
    python = str(envpath / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python'))
    if (root / 'dependencies.reproducible.txt').is_file():
        with tempfile.TemporaryDirectory() as work:
            common = [python, '-I', '-m']
            commands = [['ensurepip'], ['pip', '--isolated', 'install', '--no-index', '--only-binary=:all:',
                         '--no-deps', '--require-hashes', '--find-links', str(root / 'wheelhouse'),
                         '-r', str(root / 'dependencies.reproducible.txt')]]
            # Dependency consistency was checked by the preparer. Do not start
            # the installed task environment inside a node holding service credentials.
            for cmd in commands:
                subprocess.run(common + cmd, cwd=work, env=clean, check=True, timeout=300, stdout=subprocess.DEVNULL)


def prepare_cache(root, expected):
    """One writer per node. Only a verified, installed manifest is announced."""
    root = Path(root)
    if verify_cached(root, expected):
        return
    root.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root.parent) as work:
        path = Path(work) / 'release.zip'
        download(expected, path)
        with zipfile.ZipFile(path) as archive:
            raw, manifest = _read_manifest(archive, expected)
            if root.is_symlink():
                raise PackageError('节点版本目录无效。')
            # Never edit a sealed version in place. A running Pod can still
            # hold the old mount; keep its directory until operators drain it.
            if root.exists():
                retired = root.with_name(root.name + '.damaged-' + uuid.uuid4().hex)
                root.rename(retired)
                # A partial install had no commit marker and could never be
                # mounted by an admitted Job. Retry it from an empty tree.
                if (retired / '.cluster-preparing').is_file() and not (retired / 'cluster-manifest.json').exists():
                    shutil.rmtree(retired)
            root.mkdir()
            (root / '.cluster-preparing').touch()
            marker = root / 'cluster-manifest.json'
            for name, checksum in manifest['files'].items():
                target = _file(root, name)
                target.parent.mkdir(parents=True, exist_ok=True)
                temporary = Path(work) / 'member'
                with archive.open(name) as source, temporary.open('wb') as output:
                    shutil.copyfileobj(source, output)
                if file_digest(temporary) != checksum:
                    raise PackageError('下载的执行文件校验失败。')
                os.replace(temporary, target)
        _install(root, root / 'environment')
        (root / 'cluster-environment.sha256').write_text(_environment_hash(root), encoding='ascii')
        temporary = Path(work) / 'manifest'
        temporary.write_bytes(raw)
        os.replace(temporary, marker)
        if not verify_cached(root, expected):
            marker.unlink(missing_ok=True)
            raise PackageError('节点版本校验失败。')
        (root / '.cluster-preparing').unlink()
