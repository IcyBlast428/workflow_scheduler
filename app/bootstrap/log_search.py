"""Search the append-only, retained part of a run log using real byte offsets."""
import codecs
import os

from app.bootstrap.operations import read_run, run_path

BLOCK_BYTES = 64 * 1024
SCAN_BYTES = 4 * 1024 * 1024
PAGE_HITS = 25
CONTEXT_BYTES = 240


class SearchError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def _match(source, offset, needle, size):
    start = max(0, offset - CONTEXT_BYTES)
    source.seek(start)
    before = source.read(offset - start)
    # Keep at most the preceding line, starting at a valid code point even
    # when an unbroken line extends for megabytes.
    before = b'\n'.join(before.split(b'\n')[-2:])
    start = offset - len(before)
    if start:
        while before and before[0] & 0xc0 == 0x80:
            before = before[1:]
            start += 1
    source.seek(offset + len(needle))
    after = source.read(min(CONTEXT_BYTES, size - source.tell()))
    decoder = codecs.getincrementaldecoder('utf-8')(errors='replace')
    suffix = decoder.decode(after, final=source.tell() == size)
    return {'offset': offset, 'context_offset': start, 'before': before.decode('utf-8', 'replace'),
            'text': needle.decode('utf-8'), 'after': '\n'.join(suffix.split('\n')[:2])}


def _scan(source, needle, cursor, size):
    matches = []
    stop = min(size, cursor + SCAN_BYTES)
    while cursor < stop:
        span = min(BLOCK_BYTES, stop - cursor)
        source.seek(cursor)
        # Read just enough overlap to match a keyword starting at the last
        # byte of the block. Next request resumes *after* any reported hit.
        wanted = min(size - cursor, span + len(needle) - 1)
        block = source.read(wanted)
        if len(block) < wanted:
            raise SearchError('日志大小已发生变化，请重新搜索。', 409)
        pos = 0
        while pos < span:
            index = block.find(needle, pos)
            if index < 0 or index >= span:
                break
            matches.append(_match(source, cursor + index, needle, size))
            pos = index + len(needle)
            if len(matches) == PAGE_HITS:
                return matches, cursor + pos
        cursor += max(span, pos)
    return matches, cursor


def search_log(payload):
    if not isinstance(payload, dict):
        raise SearchError('日志搜索参数无效。')
    query = payload.get('query')
    if isinstance(query, str) and len(query) > 512:
        raise SearchError('关键词最多支持 512 个 UTF-8 字节。')
    if not isinstance(query, str) or not query.strip() or not query.isprintable():
        raise SearchError('请输入不含控制字符的日志关键词。')
    needle = query.encode('utf-8')
    if len(needle) > 512:
        raise SearchError('关键词最多支持 512 个 UTF-8 字节。')
    cursor = payload.get('offset', 0)
    size = payload.get('snapshot_size')
    if type(cursor) is not int or cursor < 0 or (size is not None and (type(size) is not int or size < cursor)):
        raise SearchError('日志搜索位置无效。')
    run_id = payload.get('run_id')
    if not isinstance(run_id, str):
        raise SearchError('执行记录不存在或无法读取。', 404)
    try:
        record = read_run(run_id)
        path = run_path(run_id, 'log')
    except ValueError as exc:
        raise SearchError('执行记录不存在或无法读取。', 404) from exc
    result = {'log_truncated': bool(record.get('log_truncated')), 'log_unavailable': False}
    missing = dict(result, log_unavailable=True, matches=[], next_offset=0, snapshot_size=0, has_more=False)
    if record.get('log_cleaned_at') or not path.is_file():
        return missing
    try:
        with path.open('rb') as source:
            actual_size = os.fstat(source.fileno()).st_size
            if size is None:
                size = actual_size
            if size > actual_size:
                raise SearchError('日志大小已发生变化，请重新搜索。', 409)
            if cursor > size:
                raise SearchError('日志搜索位置无效。')
            matches, cursor = _scan(source, needle, cursor, size)
    except (FileNotFoundError, IsADirectoryError):
        return missing
    return dict(result, matches=matches, next_offset=cursor, snapshot_size=size, has_more=cursor < size)
