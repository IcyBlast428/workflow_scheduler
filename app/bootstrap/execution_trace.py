"""Resolve Python traceback locations using only the recorded, immutable release."""
import re

from app.bootstrap import task_packages, task_source

FRAME = re.compile(r'File "([^"\n]{1,1024}\.py)", line ([1-9]\d{0,6})\b')


class ReleaseSource:
    def __init__(self, pid, code, max_size):
        version = code['task_release']
        if code.get('pid', pid) != pid:
            raise ValueError('Task mismatch')
        release = task_packages.release(pid, version)
        if code.get('package_sha256') and release['checksum'] != code['package_sha256']:
            raise ValueError('Release mismatch')
        self.pid, self.code = pid, code
        self.root = task_packages.release_dir(pid, version) / 'code'
        self.suffix = f'/{pid}/releases/{version}/code/'
        self.files = {item['path']: item for item in release['manifest']
                      if item['path'].endswith('.py') and item['size'] <= max_size}

    def resolve(self, path):
        # The installation prefix can change after migrating a data directory.
        # Never open a path supplied by a log, or match by basename alone.
        path = path.replace('\\', '/')
        if '..' in path.split('/'):
            return None
        if path.startswith('/') or re.match(r'^[A-Za-z]:/', path):
            _, marker, path = path.rpartition(self.suffix)
            if not marker:
                return None
        return path if path in self.files else None

    def read(self, name):
        item = self.files[name]
        data = task_source.read_source(dict(managed=True, task_dir=self.root), name)
        if data['kind'] != 'text' or data['sha256'] != item['sha256']:
            raise ValueError('File mismatch')
        if name == self.code.get('entry') and self.code.get('entry_sha256') and data['sha256'] != self.code['entry_sha256']:
            raise ValueError('Entry mismatch')
        return data['content']


def frames(page, identity):
    from app.bootstrap.task_access import for_task
    record, text = page['record'], page['content']
    pid, code = record['pid'], record.get('code_version') or {}
    if (record['status'] not in ('failed', 'timed_out', 'interrupted') or not code.get('task_release')
            or not text or '\ufffd' in text or 'view_code' not in for_task(identity, pid)):
        return []
    source = ReleaseSource(pid, code, 256 * 1024)
    offset = page['start_offset']
    locations = []
    for raw in text.splitlines(keepends=True):
        start = offset
        offset += len(raw.encode())
        if (start and start == page['start_offset']) or (not raw.endswith('\n') and offset < page['log_size']):
            continue
        line = raw.rstrip('\r\n')
        match = FRAME.match(line.lstrip())
        if match:
            name = source.resolve(match[1])
            if name:
                locations.append((name, int(match[2]), start, start + len(line.encode())))
    if offset != page['next_offset']:
        return []

    files, results = {}, []
    for name, number, start, end in reversed(locations[-12:]):
        if name not in files:
            if len(files) >= 4:
                continue
            try:
                files[name] = source.read(name).split('\n')
            except (ValueError, OSError):
                files[name] = []
        lines = files[name]
        if number > len(lines):
            continue
        first = max(1, number - 6)
        excerpt = [s if len(s) <= 400 else s[:399] + '…' for s in lines[first-1:number+6]]
        results.append(dict(file=name, line=number, start=start, end=end, first=first, lines=excerpt))
    return results[::-1]
