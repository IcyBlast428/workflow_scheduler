"""Collect version-pinned, line-preserving source blocks for CPU model review."""
from collections import deque
import io
import json
from pathlib import PurePosixPath
import re
import token
import tokenize

from app.shared.errors import PackageError
from app.shared.redaction import redact_text
from app.bootstrap.task_source import MAX_DEPTH, SourceError, list_source, read_source

# Cap sanitized material held by a queued job. The worker packs model-specific requests later.
MAX_PREPARED_BYTES = 192 * 1024
BLOCK_BYTES = 1400
MAX_FILES = 96
MAX_FILE_BYTES = 256 * 1024
MAX_READ_BYTES = 2 * 1024 * 1024
MAX_ENTRIES = 4096
MAX_DIRECTORIES = 256
MAX_COVERAGE_BYTES = 20 * 1024
MAX_FILE_OPTIONS = 256

_PYTHON = {'.py', '.pyw', '.pyi'}
_SHELL = {'.sh', '.bash'}
_JAVASCRIPT = {'.js', '.mjs', '.cjs', '.ts', '.tsx', '.jsx'}
_SUFFIXES = _PYTHON | _SHELL | _JAVASCRIPT | {'.sql'}
_IGNORED_DIRS = {'__pycache__', 'node_modules', 'vendor', 'venv', 'dist', 'build',
                 'site-packages', 'coverage', 'generated', 'logs', 'outputs'}
_PRIVATE_PATH = re.compile(
    r'(?:secret|credential|password|passwd|private[_-]?key|api[_-]?key|access[_-]?key|'
    r'(?:^|[._-])(?:auth[_-]?token|tokens?|keys?|settings|config|configuration)(?:[._-]|$))', re.I)
_SENSITIVE = re.compile(
    r'(?:passw(?:or)?d|passwd|(?:^|\W|_)pwd\b|secret|token|credential|private[_-]?key|api[_-]?key|'
    r'access[_-]?key|authorization|cookie|(?:^|\W|_)dsn\b|密码|密钥|令牌)', re.I)
_MASK = '"…"'
_SQL_LITERAL = re.compile(r"""(?is)^(?:r|u)?('{3}|"{3}|'|")\s*(?:select|with|insert|update|delete|merge)\b""")
_SQL_NUMBER = re.compile(r'(?i)(?<![\w$])(?:0x[0-9a-f]+|\d+(?:\.\d+)?(?:e[+-]?\d+)?)(?!\w)')


def _allowed_path(path):
    parts = path.split('/')
    return (len(path) <= 512 and len(parts) <= MAX_DEPTH and path.isprintable() and not any(c in path for c in ':\\')
            and all(p and not p.startswith('.') and not _PRIVATE_PATH.search(p)
                    and p.casefold() not in _IGNORED_DIRS for p in parts))


def _inventory(spec):
    """Published tasks have an immutable, already size-limited manifest. Loose tasks use the safe browser."""
    if spec.get('managed'):
        from app.bootstrap.version_registry import release
        try:
            manifest = release(spec['pid'], spec['task_release'])['manifest']
        except PackageError as exc:
            raise SourceError(str(exc), exc.status) from exc
        return manifest[:MAX_ENTRIES], len(manifest) > MAX_ENTRIES

    rows, folders = [], deque([''])
    truncated, entries, directories = False, 0, 0
    while folders and entries < MAX_ENTRIES and directories < MAX_DIRECTORIES:
        folder = folders.popleft()
        directories += 1
        offset = 0
        while entries < MAX_ENTRIES:
            try:
                page = list_source(spec, folder, offset)
            except SourceError:
                if not folder:
                    raise
                truncated = True
                break
            remaining = MAX_ENTRIES - entries
            items = page['entries'][:remaining]
            entries += len(items)
            for item in items:
                if item['type'] == 'directory':
                    if _allowed_path(item['path']):
                        folders.append(item['path'])
                else:
                    rows.append(item)
            truncated |= page['truncated'] or len(items) < len(page['entries'])
            if not page['has_more']:
                break
            if entries == MAX_ENTRIES:
                truncated = True
            offset = page['next_offset']
    return rows, truncated or bool(folders)


def _reviewable_path(path):
    return (_allowed_path(path) and PurePosixPath(path).suffix.lower() in _SUFFIXES
            and not path.casefold().endswith(('.min.js', '.min.css', '.bundle.js', '.generated.ts')))


def validate_review_file(file):
    if not isinstance(file, str) or not _reviewable_path(file):
        raise SourceError('请选择当前任务的可审阅源码文件。')


def _candidates(spec):
    entries, truncated = _inventory(spec)
    candidates = sorted((row for row in entries if _reviewable_path(row['path'])),
                        key=lambda row: (row['path'] != spec['main_file'], row['path']))
    return candidates, len(entries) - len(candidates), truncated


def _file_allowed(row):
    return row.get('type', 'file') == 'file' and row['size'] <= MAX_FILE_BYTES


def _selected_file(candidates, file):
    validate_review_file(file)
    row = next((row for row in candidates if row['path'] == file), None)
    if row is None:
        raise SourceError('当前任务版本中找不到所选源码文件。', 404)
    if not _file_allowed(row):
        raise SourceError('所选文件不是普通源码文件，或超过单文件审阅上限。')
    return row


def check_review_file(spec, file):
    _selected_file(_candidates(spec)[0], file)


def review_files(spec):
    candidates, _, truncated = _candidates(spec)
    files = [row['path'] for row in candidates if _file_allowed(row)]
    return dict(files=files[:MAX_FILE_OPTIONS], truncated=truncated or len(files) > MAX_FILE_OPTIONS)


def _python_literal(value):
    """Keep SQL operations inside ordinary Python strings without transmitting SQL literal values."""
    sql = _SQL_LITERAL.match(value)
    if not sql or '\\' in value:
        return _MASK + '\n' * value.count('\n')
    delimiter = sql.group(1)
    raw = value[sql.end(1):-len(delimiter)]
    try:
        return delimiter + '\n'.join(_script_lines(raw, '.sql')) + delimiter
    except ValueError:
        return _MASK + '\n' * value.count('\n')


def _python_lines(content):
    """Keep expressions and line numbers; withhold literal values, comments and credential statements."""
    offsets = [0]
    for line in content.split('\n'):
        offsets.append(offsets[-1] + len(line) + 1)
    spans, private = [], set()
    start, sensitive, formatted_start, depth = 1, False, 0, 0
    try:
        for item in tokenize.generate_tokens(io.StringIO(content).readline):
            kind = token.tok_name[item.type]
            row, col = item.start
            end_row, end_col = item.end
            if kind in ('FSTRING_START', 'TSTRING_START'):
                if not depth:
                    formatted_start = offsets[row - 1] + col
                depth += 1
            elif kind in ('FSTRING_END', 'TSTRING_END') and depth:
                depth -= 1
                if not depth:
                    spans.append((formatted_start, offsets[end_row - 1] + end_col, _MASK))
            elif not depth and kind in ('STRING', 'COMMENT'):
                spans.append((offsets[row - 1] + col, offsets[end_row - 1] + end_col,
                              '' if kind == 'COMMENT' else _python_literal(item.string)))
            if kind == 'ERRORTOKEN' and not item.string.isspace():
                raise ValueError('源码含无法可靠分词的文本')
            if kind in ('NAME', 'STRING') and _SENSITIVE.search(item.string):
                sensitive = True
            if kind in ('NEWLINE', 'ENDMARKER'):
                if sensitive:
                    private.update(range(start, end_row + 1))
                start, sensitive = end_row + 1, False
    except (tokenize.TokenError, IndentationError, SyntaxError) as exc:
        raise ValueError('源码无法安全分词') from exc
    pieces, cursor = [], 0
    for first, last, replacement in spans:
        # The formatted-string tokenizer separates the opener from its closer.
        # Restore any missing physical newlines without revealing substitutions.
        missing_lines = content.count('\n', first, last) - replacement.count('\n')
        pieces.extend((content[cursor:first], replacement + '\n' * missing_lines))
        cursor = last
    pieces.append(content[cursor:])
    lines = ''.join(pieces).split('\n')
    return ['' if i in private else line for i, line in enumerate(lines, 1)]


# SQL dollar-quoted bodies, JS template strings and shell quoted arguments may span lines.
# Mask from the opening delimiter through its close (or EOF). Preserve embedded newlines.
_LEX = re.compile(r"""--|//|/\*|\#|'|"|\x60|\$[A-Za-z_]\w*\$|\$\$""")
_BLOCK_MARK = re.compile(r'/\*|\*/')


def _script_lines(content, suffix):
    sql, shell = suffix == '.sql', suffix in _SHELL
    if suffix in _JAVASCRIPT and '`' in content and '${' in content:
        # Nested templates can contain additional quotes or backticks inside
        # expressions. A delimiter-only scanner cannot safely separate them.
        raise ValueError('包含动态模板，无法安全解析其中的字面值')
    if (shell and '<<' in content) or (sql and re.search(
            r'(?ims)^\s*\\\w|\bcopy\b[^;]*?\bfrom\s+stdin\b|\b(?:create|alter)\s+(?:user|role|login)\b', content)):
        raise ValueError('包含内嵌数据或凭据管理语句')
    if re.search(r'(?im)^.*(?:-----BEGIN [^-]*PRIVATE KEY-----|--(?:user|password|token|key)(?:[=\s]|$)|\bcurl\b.*\s-u\s)', content):
        raise ValueError('包含凭据片段')
    # Outside Python there is no uniform logical-statement boundary (SQL/JS can
    # even continue without a backslash). Withhold ambiguous credential sources.
    if _SENSITIVE.search(content):
        raise ValueError('包含凭据相关代码')
    pieces, cursor = [], 0
    match = _LEX.search(content)
    while match:
        first, opener = match.start(), match.group()
        pos = match.end()
        comment = ((opener == '--' and sql) or (opener == '#' and (shell or sql))
                   or (opener == '//' and not shell and not sql))
        if comment:
            end = content.find('\n', pos)
            end = len(content) if end < 0 else end
        elif opener == '/*' and not shell:
            end, nesting = pos, 1
            for mark in _BLOCK_MARK.finditer(content, pos):
                nesting += (1 if mark.group() == '/*' else -1)
                if not nesting:
                    end = mark.end()
                    break
            if nesting:
                end = len(content)
            comment = True
        elif opener in ("'", '"', chr(96)) or (sql and opener.startswith('$')):
            if opener.startswith('$'):
                closing = content.find(opener, pos)
                end = len(content) if closing < 0 else closing + len(opener)
            else:
                end = pos
                while end < len(content):
                    char = content[end]
                    end += 1
                    if char == '\\' and not (shell and opener == "'"):
                        end = min(len(content), end + 1)
                    elif char == opener:
                        if sql and content[end:end + 1] == opener:
                            end += 1
                        else:
                            break
        else:
            match = _LEX.search(content, pos)
            continue
        pieces.extend((content[cursor:first], ('' if comment else _MASK) + '\n' * content.count('\n', first, end)))
        cursor = end
        match = _LEX.search(content, end)
    pieces.append(content[cursor:])
    code = ''.join(pieces)
    return (_SQL_NUMBER.sub('?', code) if sql else code).split('\n')


def _line_cost(line_number, line):
    # Includes escaped source bytes, numbering and JSON/string framing.
    return len(json.dumps(line, ensure_ascii=False).encode()) + len(str(line_number)) + 6


def _blocks(path, digest, lines, state):
    base = len(json.dumps(path, ensure_ascii=False).encode()) + 96
    limit = max(BLOCK_BYTES, base + 700)
    part, hidden = [], []
    cost = base
    for index, raw in enumerate(lines, 1):
        line = raw.rstrip()
        concealed = not line.strip() or line.strip() == _MASK
        if redact_text(line) != line.strip():
            line, concealed = '', True
        size = _line_cost(index, line)
        if size + base > limit:
            state.update(status='partial', reason='有超长代码行未送入模型')
            line, concealed = '', True
            size = _line_cost(index, line)
        if part and cost + size > limit:
            if len(part) > len(hidden):
                yield cost, dict(file=path, sha256=digest, start_line=index-len(part), end_line=index-1,
                                 lines=part, hidden_lines=hidden)
            part, hidden, cost = [], [], base
        part.append(line)
        if concealed:
            hidden.append(index)
        cost += size
    if len(part) > len(hidden):
        yield cost, dict(file=path, sha256=digest, start_line=len(lines)-len(part)+1, end_line=len(lines),
                         lines=part, hidden_lines=hidden)


def sources(spec, file=None):
    candidates, excluded, truncated = _candidates(spec)
    if file is not None:
        candidates = [_selected_file(candidates, file)]
        excluded, truncated = 0, False
    states, streams, used_bytes = [], deque(), 0
    for row in candidates[:MAX_FILES]:
        path = row['path']
        state = dict(file=path, status='reviewed')
        states.append(state)
        try:
            if row.get('type', 'file') != 'file':
                raise ValueError('链接或特殊文件')
            if row['size'] > MAX_FILE_BYTES or used_bytes + row['size'] > MAX_READ_BYTES:
                raise ValueError('超出源文件读取预算')
            source = read_source(spec, path)
            used_bytes += source['size']
            if source['kind'] != 'text':
                raise ValueError('二进制文件或超出源码预览范围')
            if row.get('sha256') and source['sha256'] != row['sha256']:
                raise ValueError('文件与已发布版本不符')
            suffix = PurePosixPath(path).suffix.lower()
            lines = (_python_lines(source['content']) if suffix in _PYTHON
                     else _script_lines(source['content'], suffix))
            streams.append((state, iter(_blocks(path, source['sha256'], lines, state))))
        except (SourceError, ValueError) as exc:
            state.update(status='skipped', reason=str(exc))

    # Round-robin across files before taking the next part of a large module.
    blocks, started = [], set()
    size = 0
    while streams:
        state, stream = streams.popleft()
        item = next(stream, None)
        if item is None:
            continue
        cost, block = item
        if cost + size > MAX_PREPARED_BYTES:
            for pending, pending_stream in [(state, None), *streams]:
                if pending_stream is None or next(pending_stream, None) is not None:
                    pending.update(status='partial' if pending['file'] in started else 'skipped',
                                   reason='达到本次分析容量上限')
            break
        started.add(state['file'])
        size += cost
        blocks.append(block)
        streams.append((state, stream))

    for state in states:
        if state['file'] not in started and state['status'] != 'skipped':
            state.update(status='skipped', reason=state.get('reason') or '没有可送入模型的代码行')
    if file is not None and not blocks:
        raise SourceError(f"所选文件无法审阅。{states[0]['reason'].rstrip('。')}。")
    complete = sum(s['status'] == 'reviewed' for s in states)
    partial = sum(s['status'] == 'partial' for s in states)
    skipped = len(candidates) - complete - partial
    # Numeric counts include all discovered code files even when long Unicode
    # paths would make the interactive report or encrypted archive too large.
    listed, available = [], MAX_COVERAGE_BYTES
    for state in [*states, *(dict(file=r['path'], status='skipped', reason='达到本次源文件数量上限')
                              for r in candidates[MAX_FILES:])]:
        length = len(json.dumps(state, ensure_ascii=False).encode()) + 1
        if length > available:
            continue
        available -= length
        listed.append(state)
    coverage = dict(files_total=len(candidates), files_reviewed=complete, files_partial=partial,
                    files_skipped=skipped, files_excluded=excluded,
                    partial=bool(partial or skipped or truncated), inventory_truncated=truncated,
                    files_omitted=len(candidates)-len(listed), files=listed)
    meta = dict(entry=spec['main_file'],
                source_version=[spec['task_release'], spec['main_file']] if spec.get('task_release') else None,
                partial_files=[s['file'] for s in states if s['status'] == 'partial'], coverage=coverage)
    if file is not None:
        meta['file'] = file
    return [meta, *blocks]
