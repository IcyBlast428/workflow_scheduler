"""Read-only diagnostics for a single immutable execution. Never import task code."""
import hashlib
import json
import re
import time
from datetime import datetime

from app.bootstrap import ai_archive, ai_evidence, ai_incidents
from app.bootstrap.ai_prompts import failure_settings

from app.bootstrap.execution_trace import FRAME, ReleaseSource

_EXCEPTION = re.compile(r'\b[\w.]{0,100}(?:Error|Exception):\s*\S')
_CLOCK = re.compile(r'^\s*\[?\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d(?:[.,]\d+)?(?:Z|[+-]\d\d:?\d\d)?\]?\s*')
REUSE_SECONDS = 86400


def annotate(rows, record, identity):
    """Bind lookup to the reader's source scope, without opening files on the request thread."""
    from app.bootstrap.task_access import for_task
    pid = record.get('pid')
    code = record.get('code_version') or {}
    if not isinstance(pid, str) or not ai_evidence._PID.fullmatch(pid) or not isinstance(code, dict):
        return rows
    version = code.get('task_release')
    if not isinstance(version, str) or not ai_evidence._ID.fullmatch(version) or code.get('pid', pid) != pid:
        return rows
    scope = {k: code.get(k) for k in ('task_release', 'package_sha256', 'entry', 'entry_sha256',
                                      'dependency_sha256', 'shared_sdk_sha256')}
    scope.update(pid=pid, schedule_revision=record.get('schedule_revision'), source=record.get('source'),
                 with_code='view_code' in for_task(identity, pid))
    rows[0]['failure_scope'] = scope
    # No reuse for incomplete evidence, generic exit codes or unversioned tasks.
    logs = [row['text'] for row in rows if 'offset' in row]
    if (record.get('log_truncated') or record.get('log_error') or not logs
            or any(mark in row['text'] for row in rows for mark in
                   (ai_evidence._TRUNCATED, ai_evidence._MASK, '已省略', '\ufffd'))):
        return rows
    lines = [_CLOCK.sub('', re.sub(r'^\[L\d+\] ', '', line)) for text in logs for line in text.splitlines()]
    if any(_EXCEPTION.search(line) for line in lines):
        rows[0]['failure_signature'] = [scope, rows[0]['text'], lines]
    return rows


def comparison_key(run_id, evidence, profile):
    # Independent of prompt edits, but never of run, redacted evidence, model or source access.
    scope = [profile.get(k) for k in ('id', 'model', 'base_url')]
    return hashlib.sha256(json.dumps(['diagnosis-history', run_id, evidence, scope],
                                     ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def snapshot(report):
    """One completed generation, without nested history or stale highlights."""
    if not report or report.get('diagnosis', {}).get('reused'):
        return None
    if report.get('saved_at') and time.time() - report['saved_at'] >= ai_archive.RETENTION:
        return None
    return {k: report[k] for k in ('id', 'model', 'answer', 'diagnosis', 'timing', 'saved_at', 'status')
            if k in report}


_DYNAMIC = re.compile(
    r'(?i)\b[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\b|(?<![a-f0-9])[a-f0-9]{32}(?![a-f0-9])'
    r'|\d{4}[-/]\d{2}[-/]\d{2}(?:[ T]\d\d:\d\d:\d\d(?:[.,]\d+)?)?'
    r'|\b\d\d:\d\d:\d\d(?:[.,]\d+)?\b|(?<=[_./-])\d{6,}(?=[_. /-]|$)')
_SERIAL = re.compile(r'(?i)(\b(?:request|trace|batch|order|run|job)[ _-]?id|流水号|批次号|订单号)(\s*[:=：]\s*)[\w-]+')
_MISSING_FILE = re.compile(r"""(?<=[/\\'"])[^/\\'"\n]{1,200}(?=\.[A-Za-z0-9]{1,10}['"](?:\s|$))""")


def incident_key(evidence):
    """Stable across prompt edits and readers. No paths, messages or source are persisted."""
    signature = evidence[0].get('failure_signature') if evidence else None
    if not signature:
        return None
    scope, _, lines = signature
    error = next((i for i in reversed(range(len(lines))) if _EXCEPTION.search(lines[i])), None)
    if error is None:
        return None
    frames = [match.groups() for line in lines[:error] if (match := FRAME.match(line.lstrip()))]
    marker = f"/{scope['pid']}/releases/{scope['task_release']}/code/"
    locations = [(path.replace('\\', '/').split(marker)[-1], number) for path, number in frames]
    # Do not discard semantic values such as KeyError field names or HTTP/errno codes.
    detail = []
    for line in lines[error:] if locations else lines:
        if 'FileNotFoundError:' in line:
            line = _MISSING_FILE.sub('#', line)
        detail.append(_SERIAL.sub(r'\1\2#', _DYNAMIC.sub('#', line)))
    basis = [scope['pid'], scope['task_release'], scope.get('package_sha256'), scope.get('entry'),
             locations, detail]
    return hashlib.sha256(json.dumps(basis, ensure_ascii=False).encode()).hexdigest()


def reuse_key(evidence, profile, prompt_version):
    incident = incident_key(evidence)
    if not incident:
        return None
    scope = evidence[0]['failure_scope']
    destination = [profile.get(k) for k in ('id', 'model', 'base_url', 'disable_thinking')]
    destination.extend(failure_settings(profile))
    return hashlib.sha256(json.dumps(['same-incident', prompt_version, destination, scope, incident],
                                     ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def reusable(key):
    saved = ai_archive.load(key) if key else None
    if saved and 0 <= time.time() - saved['saved_at'] < REUSE_SECONDS:
        # Byte ranges and log line numbers belong exclusively to the original execution.
        saved.pop('highlights', None)
        saved.pop('previous', None)
        saved['diagnosis'] = {**saved['diagnosis'], 'reused': True}
        return saved
    return None


def count_saved(group, saved):
    """Recover known pre-upgrade generations once, never count copies as new calls."""
    for row in (saved.get('previous'), saved):
        if row and row.get('id') and row.get('saved_at') and not row.get('diagnosis', {}).get('reused'):
            ai_incidents.note(group, job_id=row['id'], at=datetime.fromtimestamp(row['saved_at']))


def _excerpt(scope, rows):
    from app.bootstrap import ai_optimization
    source = ReleaseSource(scope['pid'], scope, 64 * 1024)
    frames = FRAME.findall('\n'.join(row['text'] for row in rows if 'offset' in row))
    name, line = next(((file, int(number)) for path, number in reversed(frames)
                       if (file := source.resolve(path)) and ai_optimization._allowed_path(file)),
                      (None, None))
    if name not in source.files or not ai_optimization._allowed_path(name):
        return None
    lines = ai_optimization._python_lines(source.read(name))
    if line > len(lines):
        return None
    start = max(1, line - 3)
    text = '\n'.join(f'{n}: {lines[n-1][:100]}' for n in range(start, min(len(lines)+1, line+4)))
    label = f'执行版本源码 {name}（堆栈第 {line} 行附近）'
    return ai_evidence._source(label, text, code_excerpt=True)


def prepare(rows):
    """Run only on the inference worker. Unavailable code must not prevent log diagnosis."""
    scope = rows[0].get('failure_scope', {})
    source = None
    if scope.get('with_code'):
        try:
            source = _excerpt(scope, rows)
        except Exception:
            # Releases can expire, be unreadable or contain invalid Python.
            source = None
    if source:
        # Reserve room for the actual error before adding optional code.
        rows = ai_evidence._bound([*rows, source])
    with_code = bool(rows[-1].get('code_excerpt'))
    # These are review prompts, never a verdict about whether a write occurred.
    checks = []
    if with_code:
        text = rows[-1]['text']
        if re.search(r'\b(?:insert|update|delete|merge|commit|executemany|to_sql)\b', text, re.I):
            checks.append('核对数据库已提交的批次、事务回滚范围和去重条件')
        if re.search(r'\b(?:write|writelines|write_text|write_bytes|to_csv|to_excel|replace)\s*\(', text):
            checks.append('检查已生成的文件，确认追加或覆盖是否会破坏已有结果')
        if re.search(r'\.(?:post|put|patch|send|publish)\s*\(', text):
            checks.append('向接收端确认上次请求是否生效，避免重复提交')
    log_lines = sum(len(row['text'].splitlines()) for row in rows if 'offset' in row)
    code_lines = len(rows[-1]['text'].splitlines()) if with_code else 0
    return rows, {'with_code': with_code, 'reused': False, 'log_lines': log_lines, 'code_lines': code_lines,
                  'rerun_check': '。'.join(checks) or '风险尚未确认，请核对部分写入、外部调用和重复执行的影响'}
