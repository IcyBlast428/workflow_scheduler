"""Durable recovery files shared by the execution and audit queues."""
from collections import deque
import json
import os
import re
import time
import uuid
from pathlib import Path


_identifier = re.compile('[0-9a-f]{32}')


def write_json(directory, identifier, record):
    """Publish only complete records. A concurrent scan ignores the temporary file."""
    if not isinstance(identifier, str) or not _identifier.fullmatch(identifier):
        raise ValueError('invalid recovery ID')
    path = Path(directory)
    path.mkdir(parents=True, exist_ok=True)
    temporary = path / (identifier + '.' + uuid.uuid4().hex + '.tmp')
    try:
        with temporary.open('x', encoding='utf-8') as output:
            if os.name != 'nt':
                os.chmod(temporary, 0o600)
            json.dump(record, output, ensure_ascii=False)
            output.flush()
            os.fsync(output.fileno())
        replace_recovery(temporary, path / (identifier + '.json'))
        sync_directory(path)
    finally:
        temporary.unlink(missing_ok=True)


def recovery_ids(directory, limit):
    if not Path(directory).exists():
        return
    count = 0
    with os.scandir(directory) as entries:
        for entry in entries:
            if limit is not None and count >= limit:
                break
            identifier, extension = os.path.splitext(entry.name)
            if extension == '.json' and _identifier.fullmatch(identifier) and entry.is_file(follow_symlinks=False):
                yield identifier
                count += 1


class ReplayOrder:
    """Let new files pass a failed item, retrying it immediately if the batch has room."""
    def __init__(self):
        self.failures = deque(maxlen=5000)

    def defer(self, directory, identifier):
        self.failures.append(((directory, identifier), time.monotonic() + 120))

    def candidates(self, directory, limit, scan=recovery_ids):
        if limit <= 0:
            return
        now = time.monotonic()
        deferred = {key for key, until in self.failures.copy() if until > now}
        later = []
        remaining = limit
        for identifier in scan(directory, limit + len(deferred)):
            if (directory, identifier) in deferred:
                later.append(identifier)
                continue
            yield identifier
            remaining -= 1
            if not remaining:
                return
        yield from later[:remaining]


def sync_directory(directory):
    """Persist file replacement on POSIX before reporting a durable receipt."""
    if os.name == 'nt':
        return
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def replace_recovery(source, target):
    for attempt in range(40):
        try:
            os.replace(source,target)
            return
        except PermissionError:
            if os.name!='nt' or attempt==39: raise
            # Windows readers/AV may briefly retain a handle even with sharing.
            time.sleep(.025)


def open_shared_read(path):
    if os.name != 'nt':
        return Path(path).open('r',encoding='utf-8')
    import ctypes
    from ctypes import wintypes
    import msvcrt
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    create=kernel.CreateFileW
    create.argtypes=[wintypes.LPCWSTR,wintypes.DWORD,wintypes.DWORD,wintypes.LPVOID,
                     wintypes.DWORD,wintypes.DWORD,wintypes.HANDLE]
    create.restype=wintypes.HANDLE
    close=kernel.CloseHandle
    close.argtypes=[wintypes.HANDLE];close.restype=wintypes.BOOL
    # FILE_SHARE_DELETE lets os.replace/unlink proceed while this reader finishes
    # reading the old version, matching POSIX rename semantics.
    handle=create(str(Path(path).resolve()),0x80000000,0x1|0x2|0x4,None,3,0x80,None)
    if handle==ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        descriptor=msvcrt.open_osfhandle(handle,os.O_RDONLY|os.O_BINARY)
    except BaseException:
        close(handle);raise
    return os.fdopen(descriptor,'r',encoding='utf-8')
