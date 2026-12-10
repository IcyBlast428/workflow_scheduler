"""Immutable per-run output manifests and content-addressed node replicas."""
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import stat
import tempfile
from urllib.parse import urlsplit

import requests

from app.bootstrap.task_source import SourceError, _open_relative, _parts


logger = logging.getLogger(__name__)
PREFIX = 'artifact-run:'
CHUNK = 1024 * 1024
MAX_FILES = 10000
NODE = re.compile(r'[A-Za-z0-9][A-Za-z0-9.-]{0,62}')
DIGEST = re.compile(r'[a-f0-9]{64}')


def enabled():
    return bool(os.getenv('WFS_ARTIFACT_NODE'))


def _key(run_id):
    if not re.fullmatch(r'[a-f0-9]{32}', str(run_id)):
        raise SourceError('执行编号无效。')
    return PREFIX + run_id


def record(run_id):
    from app.bootstrap.admission import store
    with store() as db:
        row = db.execute('SELECT payload FROM settings WHERE key=?', (_key(run_id),)).fetchone()
    return json.loads(row[0]) if row else None


def _change(run_id, change):
    from app.bootstrap.admission import store
    key = _key(run_id)
    with store() as db:
        db.execute('BEGIN')
        row = db.execute('SELECT payload FROM settings WHERE key=?', (key,)).fetchone()
        current = json.loads(row[0]) if row else None
        value = change(current)
        if value is not None:
            db.replace('settings', ('key', 'payload'), (key, json.dumps(value, ensure_ascii=False)))


def declare(run_id, pid, trial, node):
    if not NODE.fullmatch(node) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,199}', pid):
        raise ValueError('无效的节点或任务编号。')
    identity = dict(run_id=run_id, pid=pid, trial=bool(trial), origin=node)

    def create(old):
        if old is None:
            return dict(identity, files=None, replicas=[])
        if any(old[key] != value for key, value in identity.items()):
            raise ValueError('执行的产物来源已登记。')
    _change(run_id, create)


def _ack(run_id, node, present, files=None):
    def update(old):
        if old is None:
            raise ValueError('执行的产物尚未登记。')
        replicas = set(old['replicas'])
        changed = False
        if files is not None:
            if old['origin'] != node or old['files'] not in (None, files):
                raise ValueError('封存清单与原执行不一致。')
            changed = old['files'] is None
            old['files'] = files
        if present != (node in replicas):
            if present:
                replicas.add(node)
            else:
                replicas.discard(node)
            old['replicas'] = sorted(replicas)
            changed = True
        return old if changed else None
    _change(run_id, update)


def _signature(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _safe_file(root, relative):
    parts = _parts(relative)
    stream = _open_relative(root, Path(), root, parts)
    info = os.fstat(stream.fileno())
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        stream.close()
        raise SourceError('不开放链接和特殊文件。', 403)
    return stream


def regular_files(root):
    def fail(exc):
        raise exc
    for base, directories, names in os.walk(root, onerror=fail):
        parent = Path(base)
        directories[:] = sorted(name for name in directories if not _link(parent / name))
        for name in sorted(names):
            path = parent / name
            info = path.lstat()
            if not _link(path) and stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                yield path.relative_to(root).as_posix()


def _link(path):
    return path.is_symlink() or (hasattr(path, 'is_junction') and path.is_junction())


def sealed_manifest(run):
    if not enabled():
        return None
    item = record(run['run_id'])
    if item and (item['pid'] != run['pid'] or item['trial'] != (run.get('source') == 'trial')):
        raise SourceError('产物清单与执行身份不一致。', 409)
    return item if item and item['files'] is not None else None


def manifest_listing(item, directory, offset, limit):
    prefix = directory + '/' if directory else ''
    entries = {}
    for path, metadata in item['files'].items():
        if path.startswith(prefix):
            name, slash, _ = path[len(prefix):].partition('/')
            if name:
                entries[name] = dict(name=name, path=prefix + name, type='directory' if slash else 'file',
                                     size=0 if slash else metadata['size'])
    if prefix and not entries:
        raise SourceError('目录不存在。', 404)
    ordered = sorted(entries.values(), key=lambda entry: (entry['type'] != 'directory', entry['name']))
    peers = set(json.loads(os.environ['WFS_ARTIFACT_PEERS']))
    return dict(directory=directory, entries=ordered[offset:offset + limit], has_more=offset + limit < len(ordered),
                next_offset=offset + limit, truncated=False, final=True,
                replicas=len(peers.intersection(item['replicas'])), replica_target=len(peers))


class Replica:
    def __init__(self, root, node, peers, ca, cert, key):
        if not NODE.fullmatch(node) or not isinstance(peers, dict) or node not in peers:
            raise ValueError('产物节点名称或节点清单无效。')
        for name, url in peers.items():
            parsed = urlsplit(url)
            if (not NODE.fullmatch(name) or parsed.scheme != 'https' or not parsed.hostname
                    or parsed.username or parsed.password or parsed.query or parsed.fragment
                    or parsed.path not in ('', '/')):
                raise ValueError('产物节点必须使用固定的 HTTPS 地址。')
        self.node, self.peers = node, peers
        self.root = Path(root).resolve()
        self.blobs = self.root / 'blobs'
        self.blobs.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.ca, self.cert = ca, (cert, key)
        self.verified = {}
        self.last_source = None

    @classmethod
    def configured(cls):
        return cls(os.environ['WFS_ARTIFACT_ROOT'], os.environ['WFS_ARTIFACT_NODE'],
                   json.loads(os.environ['WFS_ARTIFACT_PEERS']), os.environ['WFS_ARTIFACT_CA'],
                   os.environ['WFS_ARTIFACT_CERT'], os.environ['WFS_ARTIFACT_KEY'])

    def open_blob(self, digest, size=None):
        if not DIGEST.fullmatch(digest):
            raise SourceError('产物摘要无效。')
        stream = _safe_file(self.blobs, digest)
        try:
            info = os.fstat(stream.fileno())
            if size is not None and info.st_size != size:
                raise OSError('产物文件大小错误。')
            signature = _signature(info)
            if self.verified.get(digest) != signature:
                if hashlib.file_digest(stream, 'sha256').hexdigest() != digest:
                    raise OSError('产物摘要校验失败。')
                if signature != _signature(os.fstat(stream.fileno())):
                    raise OSError('产物校验期间发生变化。')
                if len(self.verified) >= 4096:
                    self.verified.clear()
                self.verified[digest] = signature
                stream.seek(0)
            return stream
        except BaseException:
            stream.close()
            raise

    def store_blob(self, chunks, expected=None):
        digest = hashlib.sha256()
        size = 0
        with tempfile.NamedTemporaryFile(dir=self.blobs, prefix='.part-', delete=False) as target:
            tmp = Path(target.name)
            try:
                for chunk in chunks:
                    size += len(chunk)
                    if expected and size > expected['size']:
                        raise OSError('产物超过清单登记的大小。')
                    target.write(chunk)
                    digest.update(chunk)
                metadata = dict(sha256=digest.hexdigest(), size=size)
                if expected and metadata != expected:
                    raise OSError('传输的产物与封存清单不一致。')
                target.flush()
                os.fsync(target.fileno())
                target.close()
                os.replace(tmp, self.blobs / metadata['sha256'])
                return metadata
            finally:
                target.close()
                tmp.unlink(missing_ok=True)

    def seal(self, item, output):
        if item['origin'] != self.node:
            raise ValueError('仅执行节点可以封存输出。')
        if not output.is_dir() or _link(output):
            raise OSError('执行输出目录不可用。')
        files = {}
        for path in regular_files(output):
            if len(files) >= MAX_FILES:
                raise ValueError('单次执行超过 10000 个产物，未封存清单。')
            with _safe_file(output, path) as source:
                before = _signature(os.fstat(source.fileno()))
                files[path] = self.store_blob(iter(lambda: source.read(CHUNK), b''))
                if before != _signature(os.fstat(source.fileno())):
                    raise OSError('任务文件仍在写入，稍后重试。')
        _ack(item['run_id'], self.node, True, files)

    def fetch(self, item, metadata):
        digest = metadata['sha256']
        try:
            return self.open_blob(digest, metadata['size'])
        except (OSError, SourceError):
            pass
        # When an origin node is offline, reuse a healthy peer for the rest of
        # the run rather than timing out once for every report.
        for node in sorted(item['replicas'], key=lambda n: n != self.last_source):
            if node == self.node or node not in self.peers:
                continue
            url = self.peers[node].rstrip('/') + '/blobs/' + digest
            try:
                with requests.get(url, stream=True, cert=self.cert, verify=self.ca, timeout=(4, 30),
                                  allow_redirects=False) as response:
                    if response.status_code != 200:
                        continue
                    self.store_blob(response.iter_content(CHUNK), expected=metadata)
                self.last_source = node
                return self.open_blob(digest, metadata['size'])
            except (requests.RequestException, OSError, SourceError):
                logger.warning('产物副本暂不可读 run=%s node=%s', item['run_id'], node)
        raise SourceError('暂时没有可读取的完整产物副本。', 503)

    def reconcile(self, item):
        from app.bootstrap import task_artifacts
        from app.bootstrap.operations import TERMINAL, read_run
        if item['files'] is None:
            if item['origin'] == self.node:
                run = read_run(item['run_id'])
                if run['status'] in TERMINAL and run['pid'] == item['pid']:
                    output = task_artifacts.output_directory(item['pid'], item['run_id'], trial=item['trial'])[2]
                    from app.bootstrap.artifact_workspace import finish_pending
                    finish_pending(self.root, item['run_id'], output)
                    self.seal(item, output)
            return
        for metadata in item['files'].values():
            try:
                self.fetch(item, metadata).close()
            except (OSError, SourceError):
                if self.node in item['replicas']:
                    _ack(item['run_id'], self.node, False)
                raise
        if self.node not in item['replicas']:
            _ack(item['run_id'], self.node, True)

    def reconcile_page(self, after='', limit=32, strict=False):
        from app.bootstrap.admission import store
        with store() as db:
            records = db.execute("SELECT key,payload FROM settings WHERE key LIKE 'artifact-run:%' AND key>? ORDER BY key LIMIT ?",
                                 (after, limit)).fetchall()
        for key, payload in records:
            try:
                self.reconcile(json.loads(payload))
            except Exception:
                logger.exception('产物同步待重试 run=%s node=%s', key[len(PREFIX):], self.node)
                if strict:
                    raise
        return records[-1][0] if len(records) == limit else ''
