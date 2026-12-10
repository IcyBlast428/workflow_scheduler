"""Per-run writable view for tasks producing reports relative to their code."""
import fnmatch
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile

from app.bootstrap.cluster_artifacts import _key, _link, _safe_file, regular_files
from app.bootstrap.task_source import _parts


def _selected(path, patterns):
    parts = path.split('/')
    for pattern in patterns:
        if pattern.endswith('/'):
            if path.startswith(pattern):
                return True
        else:
            match = pattern.split('/')
            if len(match) == len(parts) and all(fnmatch.fnmatchcase(a, b) for a, b in zip(parts, match)):
                return True
    return False


def prepare(base, run_id, source, entry, output):
    """Only reviewed task code is copied. Original releases remain immutable."""
    _key(run_id)
    patterns = ['output/']
    declaration = source / 'wfs-outputs.json'
    if declaration.exists():
        with _safe_file(source, declaration.name) as stream:
            raw = stream.read(16385)
        if len(raw) > 16384:
            raise ValueError('产物路径声明过大。')
        value = json.loads(raw)
        if not isinstance(value, list) or len(value) > 32:
            raise ValueError('wfs-outputs.json 应是最多 32 项的路径列表。')
        for pattern in value:
            if not isinstance(pattern, str) or any(ord(c) < 32 for c in pattern):
                raise ValueError('产物声明路径无效。')
            _parts(pattern.removesuffix('/'))
            if pattern.endswith('/') and any(c in pattern for c in '*?['):
                raise ValueError('目录声明只接受明确的相对路径。')
        patterns.extend(value)
    control = Path(base) / 'work' / run_id
    code = control / 'code'
    control.mkdir(mode=0o700, parents=True, exist_ok=False)
    try:
        code.mkdir()
        baseline = {}
        # Copy ordinary files using read-only no-follow descriptors (preserve execute bits).
        for relative in regular_files(source):
            target = code / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            with _safe_file(source, relative) as original, target.open('xb') as copied:
                shutil.copyfileobj(original, copied)
                target.chmod(0o600 | (os.fstat(original.fileno()).st_mode & 0o111))
            if _selected(relative, patterns):
                with target.open('rb') as copied:
                    baseline[relative] = hashlib.file_digest(copied, 'sha256').hexdigest()
        # The conventional empty output path can be made visible while a task is
        # running. Existing input templates in output/ stay in the private copy.
        alias = code / 'output'
        linked = False
        if not alias.exists():
            try:
                alias.symlink_to(output, target_is_directory=True)
                linked = True
            except OSError:
                alias.mkdir()
        settings = dict(patterns=patterns, baseline=baseline, linked=linked)
        (control / 'inputs.json').write_text(json.dumps(settings), encoding='utf-8')
        return code, code / entry.relative_to(source)
    except BaseException:
        shutil.rmtree(control)
        raise


def finish_pending(base, run_id, output):
    _key(run_id)
    control = Path(base) / 'work' / run_id
    if not control.exists():
        return
    if _link(control) or _link(output) or not output.is_dir():
        raise ValueError('执行工作目录无效。')
    code = control / 'code'
    if _link(code) or not code.is_dir():
        raise ValueError('执行工作目录不可用。')
    settings = json.loads((control / 'inputs.json').read_text(encoding='utf-8'))
    for relative in regular_files(code):
        if not _selected(relative, settings['patterns']):
            continue
        if settings['linked'] and relative.startswith('output/'):
            continue
        with _safe_file(code, relative) as source:
            digest = hashlib.file_digest(source, 'sha256').hexdigest()
            if digest == settings['baseline'].get(relative):
                continue
            source.seek(0)
            # Files from output/ have the same public name as WFS_OUTPUT_DIR.
            name = relative.removeprefix('output/')
            parts = _parts(name)
            target = output
            for part in parts[:-1]:
                target /= part
                if _link(target):
                    raise ValueError('产物目标目录包含链接。')
                target.mkdir(exist_ok=True)
            destination = target / parts[-1]
            if _link(destination):
                raise ValueError('产物目标文件包含链接。')
            if destination.exists():
                with _safe_file(output, name) as existing:
                    if hashlib.file_digest(existing, 'sha256').hexdigest() == digest:
                        continue
                raise ValueError('多个产物具有相同路径：' + name)
            with tempfile.NamedTemporaryFile(dir=target, delete=False) as saving:
                temporary = Path(saving.name)
                try:
                    shutil.copyfileobj(source, saving)
                    saving.flush()
                    os.fsync(saving.fileno())
                    saving.close()
                    os.replace(temporary, destination)
                finally:
                    saving.close()
                    temporary.unlink(missing_ok=True)
    shutil.rmtree(control)
