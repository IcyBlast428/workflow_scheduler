"""A deterministic summary of records and retained logs, independent of inference."""
import re

from app.bootstrap.ai_evidence import redact_text
from app.bootstrap.timebase import business_time


FAILURE_STATUSES = {'failed', 'timed_out', 'interrupted', 'skipped', 'missed', 'cancelled'}

_RECORDED = {
    'timed_out': ('超时或资源终止', '核对任务超时设置及当时的内存、CPU 限额，再决定是否重跑。'),
    'interrupted': ('执行中断', '核对调度服务事件及任务已写入的数据，再决定是否补跑。'),
    'skipped': ('任务未启动', '检查维护模式、任务并发与执行队列中的未启动原因。'),
    'missed': ('错过调度窗口', '核对计划时间、排队时长和错过的业务日期。'),
    'cancelled': ('执行已取消', '核对取消操作及任务是否已写入部分结果。'),
}
_CAUSES = {
    'launch_timeout': ('启动超时', '已派发但尚未启动业务进程，请核对启动间隔、负载与准备耗时。'),
    'timeout': ('执行超时', '核对任务超时设置和终止前的最后一条日志。'),
    'signal': ('进程被信号终止', '先核对系统日志、内存使用和外部终止操作。单凭信号无法判断是否内存不足。'),
    'resource_limit': ('资源限制信号', '核对 CPU 时间和文件大小限制。'),
    'launch_error': ('启动失败', '检查任务入口、运行环境和连接授权。'),
    'executor_error': ('执行器异常', '检查调度服务日志，确认业务是否已有部分输出。'),
}
_LOG_RULES = (
    (re.compile(r'\b(?:ModuleNotFoundError|ImportError)\b|\bNo module named\b', re.I),
     '依赖错误线索', '核对当前任务版本的依赖清单和运行环境。'),
    (re.compile(r'\bPermissionError\b|\bpermission denied\b|\baccess (?:is )?denied\b|权限不足|拒绝访问', re.I),
     '权限错误线索', '按日志里报错的资源检查运行帐号权限或任务连接授权。'),
    (re.compile(r'\bFileNotFoundError\b|\bNo such file or directory\b|找不到指定的文件', re.I),
     '文件缺失线索', '核对错误中的路径、任务入口和发布包内的资源文件。'),
    (re.compile(r'\b(?:TimeoutError|ConnectTimeout|ReadTimeout)\b|\bconnection timed out\b|连接超时', re.I),
     '调用超时线索', '核对报错调用的目标、连通性和调用超时设置。'),
)
_ERROR_LINE = re.compile(r'\b(?:[A-Za-z_]*(?:Error|Exception)\s*:|ERROR\b)|失败|异常', re.I)
_EXIT = re.compile(r'^Process exited with code -?\d+\.', re.I)


def _short(text):
    return (text[:319] + '…') if len(text) > 320 else text


def _version(record):
    code = record.get('code_version')
    if not isinstance(code, dict):
        return None, None
    return code.get('task_release'), code.get('entry')


def _time(value):
    try:
        return business_time(value) if isinstance(value, str) and value else None
    except (ValueError, OverflowError):
        return None


def _references(record):
    from app.bootstrap.operations import list_runs

    pid = record.get('pid')
    version = _version(record)
    before = _time(record.get('start_time') or record.get('created_at'))
    if not pid or not before or record.get('source') == 'trial':
        return {}
    latest = same_version = None
    config_revision = record.get('schedule_revision')
    # One bounded read for both the code-version reference and observed changes.
    for candidate in list_runs(pid, limit=40):
        if not isinstance(candidate, dict):
            continue
        identifier = candidate.get('run_id') or ''
        ended = _time(candidate.get('end_time'))
        if (candidate.get('pid') != pid or candidate.get('status') != 'success' or candidate.get('source') == 'trial'
                or not ended or ended >= before or not isinstance(identifier, str) or not re.fullmatch(r'[a-f0-9]{32}', identifier)):
            continue
        candidate_version = _version(candidate)
        if latest is None or ended > latest[0]:
            latest = (ended, identifier, candidate_version[0], candidate.get('schedule_revision'))
        if version[0] and candidate_version == version and (same_version is None or ended > same_version[0]):
            same_version = (ended, identifier)

    result = {}
    if same_version:
        ended, identifier = same_version
        result['previous_success'] = {'run_id': identifier, 'end_time': ended.isoformat(' ', timespec='seconds')}
    if latest:
        ended, identifier, old_release, old_revision = latest
        changes = []
        if old_release and version[0] and old_release != version[0]:
            changes.append({'label': '代码版本', 'before': str(old_release)[:12], 'after': str(version[0])[:12]})
        config_known = all(type(value) is int and value > 0 for value in (config_revision, old_revision))
        if config_known and old_revision != config_revision:
            changes.append({'label': '调度配置版本', 'before': str(old_revision), 'after': str(config_revision)})
        if changes:
            result['changes'] = {'run_id': identifier, 'end_time': ended.isoformat(' ', timespec='seconds'),
                                 'items': changes, 'config_known': config_known}
    return result


def _clue_line(line):
    return _ERROR_LINE.search(line) or any(rule.search(line) for rule, _, _ in _LOG_RULES)


def _log_clue(log):
    raw = log.get('content') or ''
    clue = next((line.strip() for line in reversed(redact_text(raw).splitlines()) if _clue_line(line)), '')
    start = log.get('start_offset')
    if clue and type(start) is int and '\ufffd' not in raw:
        offset = start + len(raw.encode('utf-8'))
        for line in reversed(raw.splitlines(keepends=True)):
            offset -= len(line.encode('utf-8'))
            if _clue_line(line) and redact_text(line) == clue:
                return clue, offset
    return clue, None


def _history_clue(run_id, pid):
    """Read only this execution's bounded, redacted error line, never a file offset."""
    from app.bootstrap.database import GaussDB
    with GaussDB() as db:
        for table in ('wfs_run_history', 'wfs_run_history_archive'):
            rows = db.execute_query_sql(
                f'SELECT right(tasklog,65536) FROM {table} WHERE id=? AND pid=? ORDER BY end_time DESC LIMIT 1',
                params=(run_id, pid))
            if rows:
                clue, _ = _log_clue({'content': rows[0][0]})
                return _short(clue)
    return ''


def failure_evidence(page, offset):
    record = page['record']
    status = record.get('status')
    if status not in FAILURE_STATUSES:
        return None

    from app.bootstrap.snapshot_cache import cached
    reason = redact_text(str(record.get('reason') or '')[:8192])
    clue, log_offset = '', None
    if (status in ('failed', 'timed_out') and record.get('source') != 'trial' and record.get('pid')
            and (record.get('log_truncated') or record.get('log_error'))):
        try:
            clue = cached(('failure-history-clue', record['run_id'], record['pid']), 15,
                          lambda: _history_clue(record['run_id'], record['pid']))
            if clue == _short(reason):
                clue = ''
        except Exception:
            # The original log page remains usable if the optional history read fails.
            clue = ''
    log = page
    # Historical log pages must not change which evidence is displayed.
    if not clue:
        if not page.get('log_unavailable') and offset != 'tail' and (page.get('start_offset') or page.get('has_more')):
            from app.bootstrap.operations import read_log
            try:
                log = read_log(record['run_id'], 'tail')
            except (OSError, ValueError, KeyError):
                log = {'log_unavailable': True}
        clue, log_offset = _log_clue(log)

    recorded = _CAUSES.get(record.get('exit_cause')) or _RECORDED.get(status)
    if recorded:
        category, next_check = recorded
    else:
        matched = next(((category, check) for text in (reason, clue) for rule, category, check in _LOG_RULES
                        if rule.search(text)), None)
        category, next_check = matched or (
            ('进程异常退出', '查看退出码对应的日志，核对首个异常与任务输出。') if _EXIT.match(reason) else
            ('原因待核查', '查看原始执行日志、任务版本和运行环境。'))

    references = {}
    try:
        references = cached(('failure-references', record['run_id']), 15, lambda: _references(record))
    except (OSError, ValueError, KeyError):
        pass  # This optional comparison must not affect access to the execution itself.

    return {'category': category, 'reason': _short(reason), 'log_clue': _short(clue) if clue != reason else '',
            'next_check': next_check, 'log_available': not log.get('log_unavailable'), 'log_offset': log_offset,
            'previous_success': None, **references}
