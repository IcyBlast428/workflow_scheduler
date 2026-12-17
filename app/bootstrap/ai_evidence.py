"""Bounded read-only evidence for model requests; no model calls or task execution."""
from collections import Counter, defaultdict
import difflib
from pathlib import Path
import re


class EvidenceError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


_MASK = '［已脱敏］'
_TRUNCATED = ' …［节选］'
_SECRET_KEY = re.compile(
    r'''(?ix)(?:(?<![\w.-])[\w.-]{0,80}(?:password|passwd|pwd|secret|token|api[_-]?key|private[_-]?key|
    access[_-]?key|authorization|cookie|credential|connection[_-]?string|dsn)|
    密码|密钥|令牌)["']?\s*(?:[:=]|\s+--?\s*|\s+(?=["']))'''
)
_URI = re.compile(r'(?i)\b(?:[a-z][\w+.-]*://[^\s\'"<>]+|jdbc:[^\s\'"<>]+)')
_AUTH = re.compile(r'(?i)\b(?:Bearer|Basic)\s+[A-Za-z0-9._~+/=-]+')
_TOKEN = re.compile(r'\b(?:eyJ[\w-]+\.[\w-]+\.[\w-]+|(?:sk-|glpat-|gh[pousr]_)[\w-]{8,})\b')
_PEM = re.compile(r'-----BEGIN [^-\r\n]*PRIVATE KEY-----[\s\S]*?(?:-----END [^-\r\n]*PRIVATE KEY-----|\Z)')
_KEY_BODY = re.compile(r'^\s*[+\- ]?\s*[a-zA-Z0-9+/]{48,}={0,2}\s*$')
_MULTILINE_SECRET = re.compile(r'''(?:[:=]\s*(?:[\[(\\|>]|"""|\x27\x27\x27)?|-----BEGIN .*PRIVATE KEY-----)\s*$''')
_ID = re.compile(r'[a-f0-9]{32}')
_PID = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9_-]{0,199}')
_ROLES = {'admin', 'maintainer', 'operator', 'viewer'}
_LOG_SELECTION = re.compile(r'〔重点日志[：:]\s*([^〕]{0,160})〕')
_LOG_METADATA = re.compile(r'〔重点日志[^〕\r\n]*(?:〕|(?=\r?$))', re.M)
_LOG_ID = re.compile(r'L[1-9][0-9]{0,5}')
_MAX_LOG_HIGHLIGHTS = 4


def redact_text(text):
    """Drop complete credential-bearing lines before excerpting logs, diff or questions."""
    text = _PEM.sub(_MASK, str(text or ''))
    lines = []
    for line in text.splitlines():
        if _SECRET_KEY.search(line) or _KEY_BODY.fullmatch(line) or re.search(
                r'(?i)(?:^|\s)--?(?:password|token|secret|api-key)\s+\S', line):
            lines.append(_MASK)
            if _MULTILINE_SECRET.search(line):
                # Continuation syntax varies across logs, YAML and Python. Drop the remainder of this excerpt.
                break
        else:
            lines.append(_TOKEN.sub(_MASK, _AUTH.sub(_MASK, _URI.sub(_MASK, line))))
    return '\n'.join(lines).strip()


def _clip(value, limit):
    return value if len(value) <= limit else value[:max(0, limit - len(_TRUNCATED))] + _TRUNCATED


def _source(label, text, **target):
    return dict(label=label, text=text, **target)


def _bound(sources):
    rows = []
    chars, byte_count = 4000, 9000
    for source in sources:
        label = _clip(redact_text(source['label']), 130)
        allowance = min(chars - len(label), 1350)
        remaining = byte_count - len(label.encode())
        if allowance < 70 or remaining < 180:
            break
        text = _clip(redact_text(source['text']), allowance)
        if len(text.encode()) > remaining:
            text = text.encode()[:remaining - len(_TRUNCATED.encode())].decode('utf-8', 'ignore') + _TRUNCATED
        chars -= len(label + text)
        byte_count -= len((label + text).encode())
        rows.append(dict(source, label=label, text=text))
    if len(rows) < len(sources) and rows:
        # Preserve the output budget when only some sources fit.
        rows[-1]['text'] = rows[-1]['text'][:-26] + '［后续证据已省略］' if len(rows[-1]['text']) >= 26 else '…'
    return rows


def authorize(kind, form, identity):
    if not isinstance(identity, dict) or identity.get('role') not in _ROLES:
        raise EvidenceError('请重新登录。', 403)
    if not isinstance(form, dict) or kind not in ('failure', 'description', 'optimization', 'release', 'matrix', 'docs'):
        raise EvidenceError('未知的分析请求。')
    if kind in ('description', 'release', 'optimization'):
        pid = form.get('pid')
        if not isinstance(pid, str) or not _PID.fullmatch(pid):
            raise EvidenceError('任务编号无效。')
        if kind == 'release' and (not isinstance(form.get('version'), str) or not _ID.fullmatch(form['version'])):
            raise EvidenceError('任务版本编号无效。')
        from app.bootstrap.task_access import for_task
        permissions = set(for_task(identity, pid))
        if (('publish' if kind == 'release' else 'view_code') not in permissions
                or (kind == 'description' and not permissions.intersection({'schedule', 'publish'}))):
            raise EvidenceError('没有查看这项任务资料的权限。', 403)
        if kind == 'optimization' and 'file' in form:
            from app.bootstrap.ai_optimization import validate_review_file
            from app.bootstrap.task_source import SourceError
            try:
                validate_review_file(form['file'])
            except SourceError as exc:
                raise EvidenceError(str(exc), exc.status) from exc
    elif kind == 'failure':
        if not isinstance(form.get('run_id'), str) or not _ID.fullmatch(form['run_id']):
            raise EvidenceError('执行编号无效。')
        if form.get('_source_pid'):
            from app.bootstrap.task_access import for_task
            if 'view_code' not in for_task(identity, form['_source_pid']):
                raise EvidenceError('没有查看这项任务代码诊断的权限。', 403)
    elif kind == 'matrix':
        if str(form.get('limit', 25)) not in ('10', '25'):
            raise EvidenceError('最近执行次数可选 10 或 25。')
        category = form.get('category', '')
        if not isinstance(category, str) or len(category) > 128:
            raise EvidenceError('任务分类无效。')
    elif kind == 'docs':
        if identity['role'] != 'admin':
            raise EvidenceError('仅管理员可以使用任务示例与文档。', 403)
        question = form.get('question')
        if not isinstance(question, str) or not question.strip() or len(question) > 500:
            raise EvidenceError('请输入 1 至 500 字的文档问题。')


def build_evidence(kind, form, identity):
    authorize(kind, form, identity)
    if kind == 'optimization':
        # Numbered source blocks have their own per-batch limits. The generic
        # excerpt limiter would truncate lines and invalidate review coordinates.
        return optimization_sources(form)
    if kind == 'failure':
        from app.bootstrap import ai_failure, ai_incidents
        rows, record = _failure(form)
        evidence = ai_failure.annotate(_bound(rows), record, identity)
        ai_incidents.note(ai_failure.incident_key(evidence), run_id=form['run_id'],
                          at=record.get('end_time') or record.get('created_at'))
        return evidence
    builders = {'description': _description,
                'release': _release, 'matrix': _matrix, 'docs': _docs}
    return _bound(builders[kind](form))


def _number_log_lines(text, lines, offsets, start):
    # Match redact_text's trimming of blank lines before comparing line positions.
    while lines and not lines[0].strip():
        lines = lines[1:]
        start += 1
    while lines and not lines[-1].strip():
        lines = lines[:-1]
    display_lines = text.splitlines()
    # A multiline redaction can change which original line corresponds to a row.
    if len(display_lines) != len(lines):
        return text, {}
    candidates = {}
    for local_index, display in enumerate(display_lines):
        line_text = lines[local_index].splitlines()[0]
        index = start + local_index
        if not display.strip() or display.strip() != line_text.strip() or (index == 0 and offsets[0]):
            continue
        label = f'L{index + 1}'
        numbered = f'[{label}] {display}'
        display_lines[local_index] = numbered
        candidates[numbered] = (label, offsets[index], offsets[index] + len(line_text.encode('utf-8')))
    return '\n'.join(display_lines), candidates


def failure_response(raw_answer, evidence):
    """Return plain display text and exact ranges from evidence that reached the model."""
    body, _, trailer = raw_answer.rstrip().rpartition('\n')
    trailer = trailer.strip()
    if not trailer.startswith('〔重点日志') and not (trailer and '〔重点日志'.startswith(trailer)):
        return _LOG_METADATA.sub('', raw_answer).rstrip(), []
    body = _LOG_METADATA.sub('', body).rstrip()
    match = _LOG_SELECTION.fullmatch(trailer)
    if not match:
        return body, []
    labels = match[1].strip()
    if labels.startswith('[') and labels.endswith(']') and not re.search(r'[\[\]]', labels[1:-1]):
        labels = labels[1:-1]
    selected = set()
    for item in re.split('[,，、]', labels):
        label = item.strip()
        if label.startswith('[') and label.endswith(']'):
            label = label[1:-1].strip()
        if _LOG_ID.fullmatch(label):
            selected.add(label)
    ranges = []
    for source in evidence:
        candidates = source.get('log_candidates', {})
        # Omit lines shortened by evidence clipping, even when their ID is still visible.
        for line in source['text'].splitlines():
            if line in candidates:
                label, start, end = candidates[line]
                if label in selected:
                    ranges.append({'start': start, 'end': end})
                    selected.remove(label)
                    if len(ranges) == _MAX_LOG_HIGHLIGHTS:
                        return body, ranges
    return body, ranges


def _failure_windows(lines, record):
    """Prefer the exception over noisy shutdown logs. Keep a task frame across library calls."""
    from app.bootstrap.execution_trace import FRAME
    exception = re.compile(r'^\s*(?:[\w.]+(?:Error|Exception|Interrupt|Exit)|Exception|Error)\s*[:：]')
    clue = re.compile(r'error|exception|traceback|failed|timeout|超时|失败|异常', re.I)
    reverse = range(len(lines) - 1, -1, -1)
    focus = next((i for i in reverse if exception.match(lines[i])), None)
    if focus is None:
        focus = next((i for i in reverse if clue.search(lines[i])), len(lines) - 1)
    start, end = max(0, focus - 2), min(len(lines), focus + 2)
    version = (record.get('code_version') or {}).get('task_release')
    marker = f"/{record.get('pid')}/releases/{version}/code/"
    for i in range(focus, -1, -1):
        if lines[i].lstrip().startswith('Traceback ('):
            break
        match = FRAME.match(lines[i].lstrip())
        if not match:
            continue
        path = match[1].replace('\\', '/')
        if marker in path or not (path.startswith('/') or re.match(r'^[A-Za-z]:/', path)):
            if i < start:
                yield i, min(start, i + 2)
            break
    yield start, end


def _failure(form):
    from app.bootstrap.operations import read_log
    try:
        page = read_log(form['run_id'], 'tail')
    except ValueError as exc:
        raise EvidenceError('找不到这次执行。', 404) from exc
    record = page['record']
    if record.get('status') not in ('failed', 'timed_out', 'interrupted', 'missed', 'skipped', 'cancelled'):
        raise EvidenceError('请选择已结束的异常执行记录。', 409)
    version = record.get('code_version') or {}
    metadata = (f"任务 {record.get('task_name')}，状态 {record['status']}，代码版本 {version.get('task_release') or '未记录'}，"
                f"本次执行的重试序号 {record.get('retry_attempt') or 0}（0 表示原始执行）。"
                f"\n执行说明：{record.get('reason') or '未记录'}")
    rows = [_source('执行记录', _clip(redact_text(metadata), 550))]
    if page['log_unavailable'] or not page['content']:
        return rows + [_source('日志范围', '日志已清理、未生成或为空；无法据此确定具体原因。')], record
    # Use existing 64 KiB paging; do not deserialize task arguments or read entire log files.
    lines = page['content'].splitlines(keepends=True)
    offsets = [page['start_offset']]
    for line in lines:
        offsets.append(offsets[-1] + len(line.encode()))
    verified_encoding = '\ufffd' not in page['content'] and page.get('next_offset', offsets[-1]) == offsets[-1]
    rows.append(_source('日志取样范围', f"保留日志 {page['log_size']} 字节，读取末尾一页，从字节 {page['start_offset']} 开始。"
                        + ('日志已达到保留容量上限，后续输出已丢弃。' if record.get('log_truncated') else '以下仅为选取的行。')))
    for start, end in _failure_windows(lines, record):
        excerpt = ''.join(lines[start:end])
        # A line excerpt may start inside a private key or multiline credential literal.
        prefix = ''.join(lines[:start])
        if prefix.rfind('-----BEGIN ') > prefix.rfind('-----END ') or any(
                _SECRET_KEY.search(line) and _MULTILINE_SECRET.search(line)
                for line in lines[max(0, start - 8):start]):
            excerpt = '［可能包含多行凭据，本片段已省略］'
        text = redact_text(excerpt)
        candidates = {}
        if verified_encoding:
            text, candidates = _number_log_lines(text, lines[start:end], offsets, start)
        # Bound each line separately so a long preceding message cannot crowd out the error.
        text = '\n'.join(_clip(line, 320) for line in text.splitlines())
        row = _source('执行日志', text, offset=offsets[start])
        if candidates:
            row['log_candidates'] = candidates
        rows.append(row)
    return rows, record


def _task_spec(form):
    from app.bootstrap.task_loader import discover_task_specs
    spec = next((s for s in discover_task_specs() if s['pid'] == form['pid']), None)
    if not spec:
        raise EvidenceError('任务不存在。', 404)
    return spec


def optimization_sources(form, expected_version=None):
    from app.bootstrap.ai_optimization import sources
    from app.bootstrap.task_source import SourceError
    try:
        spec = _task_spec(form)
        version = _source_version(spec)
        if expected_version is not None and version != expected_version:
            raise EvidenceError('代码版本或入口已变化，请刷新任务后重新分析。', 409)
        rows = sources(spec, file=form.get('file'))
        rows[0]['source_version'] = version
        return rows
    except SourceError as exc:
        raise EvidenceError(str(exc), exc.status) from exc


def optimization_files(form, identity):
    from app.bootstrap.ai_optimization import review_files
    from app.bootstrap.task_source import SourceError
    authorize('optimization', form, identity)
    try:
        return review_files(_task_spec(form))
    except SourceError as exc:
        raise EvidenceError(str(exc), exc.status) from exc


def _description(form):
    from app.bootstrap.ai_task_source import description_sources
    from app.bootstrap.task_source import SourceError
    spec = _task_spec(form)
    try:
        rows = description_sources(spec)
    except SourceError as exc:
        raise EvidenceError(str(exc), exc.status) from exc
    rows[0]['source_version'] = _source_version(spec)
    return rows


def _source_version(spec):
    if spec.get('task_release'):
        return [spec['task_release'], spec['main_file']]
    return None


def quick_lookup_evidence(kind, form):
    if kind in ('description', 'optimization'):
        spec = _task_spec(form)
        stamp = _source_version(spec)
        if stamp:
            if kind == 'optimization' and 'file' in form:
                from app.bootstrap.ai_optimization import check_review_file
                from app.bootstrap.task_source import SourceError
                try:
                    check_review_file(spec, form['file'])
                except SourceError as exc:
                    raise EvidenceError(str(exc), exc.status) from exc
            return [{'source_version': stamp}]
    return None


def _file_lines(packages, pid, release, manifest, name):
    if name not in manifest:
        return []
    if manifest[name].get('size', 0) > 64 * 1024:
        raise ValueError()
    root = packages.release_dir(pid, release['version']) / 'code'
    path = (root / name).resolve()
    if root.is_symlink() or not path.is_relative_to(root.resolve()) or not path.is_file():
        raise ValueError()
    with path.open('rb') as stream:
        data = stream.read(65537)
    if len(data) > 65536 or b'\0' in data:
        raise ValueError()
    return data.decode('utf-8-sig').splitlines()


def _release(form):
    from app.bootstrap import task_packages as packages
    pid, version = form['pid'], form['version']
    try:
        active = packages.task(pid).get('active_version')
        selected = packages.release(pid, version)
        current = packages.release(pid, active) if active else {}
    except packages.PackageError as exc:
        raise EvidenceError(str(exc), exc.status) from exc
    before = {f['path']: f for f in current.get('manifest', [])}
    after = {f['path']: f for f in selected['manifest']}
    changed = sorted((n for n in before.keys() | after.keys() if before.get(n) != after.get(n)),
                     key=lambda n: (n != selected.get('main_file'), n != 'requirements.txt', n))
    rows = [_source('版本对比范围', f"当前版本 {active or '无'} → 所选版本 {version}；入口 {selected.get('main_file')}；"
                    f"共 {len(changed)} 个文件变更。以下仅节选 Python 源码及 requirements.txt 的差异，其他文件仅计数。"
                    f"独立依赖清单{'已变更' if current.get('requirements', []) != selected.get('requirements', []) else '未变更'}。")]
    eligible = [n for n in changed if (n.endswith('.py') or n == 'requirements.txt')
                and not re.search(r'(?i)(?:secret|credential|passwd|password|private.?key|token|(?:^|/)\.env)', n)]
    for name in eligible[:4]:
        summary = '新增' if name not in before else '删除' if name not in after else '修改'
        try:
            old = _file_lines(packages, pid, current, before, name)
            new = _file_lines(packages, pid, selected, after, name)
            diff = difflib.unified_diff(old, new, n=1, lineterm='')
            chunk = []
            size = 0
            for line in diff:
                chunk.append(line)
                size += len(line) + 1
                if size > 1500:
                    chunk.append('［文件差异已截断］')
                    break
            detail = _clip(redact_text('\n'.join(chunk)), 850)
        except (OSError, ValueError):
            detail = '文件超限、不可读取或非 UTF-8 文本，仅提供变更类型。'
        rows.append(_source(f'{summary} · {name}', detail or '文本无可见行差异。', path=name))
    return rows


_SIGNATURES = (
    ('连接超时', r'connection timed out|connect(?:ion)?timeout|连接超时'),
    ('连接被拒绝', r'connection refused|连接被拒绝'),
    ('缺少 Python 模块', r'modulenotfounderror|no module named'),
    ('权限相关', r'permission denied|permissionerror|权限不足'),
    ('查询超时', r'statement timeout|query timeout|查询超时'),
    ('内存相关', r'memoryerror|out of memory|内存不足'),
)


def _recent_signatures(run_ids):
    import json
    from app.bootstrap.database import GaussDB
    if not run_ids:
        return {}
    placeholders = ','.join('?' for _ in run_ids)
    with GaussDB() as db:
        rows = db.execute_query_sql(
            f'SELECT run_id,payload FROM wfs_executions WHERE run_id IN ({placeholders})', params=tuple(run_ids))
    result = {}
    for run_id, payload in rows:
        reason = str(json.loads(payload).get('reason') or '')[:2000]
        for label, pattern in _SIGNATURES:
            if re.search(pattern, reason, re.I):
                result[str(run_id)] = label
                break
    return result


def _matrix(form):
    from app.bootstrap.recent_execution_matrix import cached_snapshot
    limit = str(form.get('limit', 25))
    category = form.get('category')
    tasks = [t for t in cached_snapshot(limit)['tasks'] if not category or t['group'] == category]
    failures = []
    total = 0
    for task in tasks:
        total += len(task['records'])
        failures.extend((task, r) for r in task['records'] if r['status'] in ('failed', 'timed_out'))
    failures.sort(key=lambda pair: (pair[1]['time'], pair[1]['run_id']), reverse=True)
    # Classify a fixed sample from recorded reason fields with a single query; never open a log per red cell.
    signatures = _recent_signatures([r['run_id'] for _, r in failures[:50]])
    groups = defaultdict(list)
    for task, record in failures:
        signature = signatures.get(record['run_id'], '无细分线索')
        groups[(task['group'], record['status'], signature)].append((task, record))
    rows = [_source('矩阵统计范围', f"分类 {category or '全部'}；{len(tasks)} 个任务各自最近 {limit} 次，共 {total} 次实际记录，"
                    f"其中失败或超时 {len(failures)} 次。各任务时间窗口不同。错误特征仅匹配最近最多 50 条异常的执行说明，不用于判定共同根因。"
                    f"共 {len(groups)} 个异常分组，最多展示数量最高的 12 组。")]
    for (group, status, signature), pairs in sorted(groups.items(), key=lambda item: (-len(item[1]), item[0]))[:12]:
        task, record = pairs[0]
        counts = Counter(t['pid'] for t, _ in pairs)
        names = dict.fromkeys(t['name'] for t, _ in pairs)
        rows.append(_source(f"{group} · {'失败' if status == 'failed' else '超时'} · {signature}",
                            f"{len(pairs)} 次、{len(counts)} 项任务；最近 {record['time']}。任务示例：" +
                            '、'.join(_clip(n, 55) for n in list(names)[:4]),
                            run_id=record['run_id'], run_ids=[r['run_id'] for _, r in pairs[:5]],
                            pid=task['pid'], query_start=record.get('query_start', ''), query_end=record.get('query_end', '')))
    return rows


# Fixed shipped documents only. Never resolve a user question, URL or path into a file to read.
_ROOT = Path(__file__).resolve().parents[2]
_DOCUMENTS = (
    ('docs/ai-models.md', 'AI 模型配置 模型接入 模型切换 推理 失败原因 任务说明 性能 优化'),
    ('docs/database-usage.md', '数据库 NewDB 增删改查 异步 事务 SQL 示例'),
    ('docs/business-database-connections.md', '连接授权 Nacos 权限 凭据 连接标识 多个业务库'),
    ('docs/task-packages.md', 'GitLab 任务发布 回滚 版本 代码入口 依赖 包'),
    ('docs/task-dispatch.md', '排队 并发 错峰 调度 重放 重跑'),
    ('docs/task-environments-and-nexus.md', '依赖安装 pip 缺包 Nexus 虚拟环境'),
    ('docs/task-outputs-and-projects.md', '输出文件 目录 环境变量 业务日期 参数 下载'),
    ('examples/tasks/feature_suite/business_backfill/README.md', '业务日期 昨天 补跑 幂等 手工参数'),
    ('examples/tasks/feature_suite/retry_once/README.md', '失败重试 示例'),
    ('docs/task-schema-and-tags.md', 'DDL 标签 建表'),
)


def _terms(text):
    terms = set(re.findall(r'[a-z][a-z0-9_]+', text.lower()))
    for word in re.findall(r'[\u3400-\u9fff]+', text):
        terms.update(word[i:i+2] for i in range(len(word)-1))
    return terms - {'任务', '请问', '一下', '如何', '什么', '怎么', '可以', '我想', '想要', '一个', '在哪', '应该', '是否', '需要'}


def _docs(form):
    terms = _terms(redact_text(form['question']))
    matches = []
    for path, keywords in _DOCUMENTS:
        try:
            with (_ROOT / path).open(encoding='utf-8') as stream:
                doc = stream.read(40000)
        except OSError:
            continue
        for section in re.split(r'(?m)(?=^#{1,4} )', doc):
            title, _, body = section.strip().partition('\n')
            if not body.strip():
                continue
            heading = title.lstrip('# ').strip()
            # Preserve adjacent steps/code context and choose the matching passage within long sections.
            for pos in range(0, len(body), 640):
                passage = body[max(0, pos-80):pos+640].strip()
                score = (len(terms & _terms(keywords)) * 2 + len(terms & _terms(heading)) * 3 +
                         len(terms & _terms(passage)))
                if score:
                    matches.append((score, path, heading, passage))
    results = []
    picked = set()
    for _, path, heading, passage in sorted(matches, key=lambda match: -match[0]):
        if (path, heading) in picked:
            continue
        picked.add((path, heading))
        results.append(_source(f'{path} · {heading}', passage, path=path))
        if len(results) == 4:
            break
    if not results:
        raise EvidenceError('现有任务文档未找到相关段落，可尝试具体的功能名或连接类型。', 422)
    return results
