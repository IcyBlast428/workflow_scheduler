"""Bounded execution evidence for task chat. No model calls or writes to the run journal."""
from collections import Counter
from datetime import date, timedelta
import json
import re

from app.bootstrap import ai_evidence as evidence, ai_failure, operations
from app.bootstrap.database import GaussDB
from app.bootstrap.timebase import business_now, business_time

_LABEL = dict(success='成功', failed='失败', timed_out='超时', interrupted='中断',
              cancelled='取消', skipped='跳过', missed='错过')
_FAILURE = re.compile('失败|报错|错误|出错|异常|故障|挂了|没跑通|没成功|不成功|超时|中断|崩溃|error|fail|timeout', re.I)
_RUNTIME = re.compile(r'最近|近期|上一?次|上回|最后一次|历史|日志|记录|成功率|耗时|用时|跑了|跑得|成功了|运行情况|执行情况|运行结果|执行结果|重试了|取消|跳过|错过|恢复|哪次|几次|这次|log\b', re.I)
_COUNT = re.compile(r'(?:最?近|过去|前)\s*(\d+|一|两|三|五|十)\s*次')
_DAYS = re.compile(r'(?:最?近|过去|这)\s*(\d+|一|两|三|五|七|十|三十)\s*天')
_DATE = re.compile(r'(?<!\d)(\d{4})[-年/](\d{1,2})[-月/](\d{1,2})日?(?!\d)')
_NUM = {'一':1, '两':2, '三':3, '五':5, '七':7, '十':10, '三十':30}


def _number(match):
    n = match[1]
    return int(n) if n.isdigit() else _NUM[n]


def plan(question, previous):
    """Only server-constructed choices reach SQL. A follow-up can retain its original log."""
    day = next((word for word in ('今天', '今日', '昨天', '昨日', '前天') if word in question), '')
    dates = _DATE.findall(question)
    count, days = _COUNT.search(question), _DAYS.search(question)
    if count and _number(count) == 1 and re.match(r'的?(失败|报错|错误|异常|超时|中断|成功)', question[count.end():]):
        count = None  # 最近一次失败 may precede a more recent successful execution.
    week = re.search('近一周|过去一周|最近一周', question)
    follow = previous and re.search('这次|那次|刚才|具体|为什么|原因|怎么|如何|修复|哪一?行|解决|继续|再说|建议|重试|日志', question)
    if not (follow or day or dates or count or days or week or _RUNTIME.search(question) or _FAILURE.search(question)):
        return None
    if (follow and all(r.get('log') for r in previous)
            and not (day or dates or days or count or week
                     or re.search('最近|上一?次|最新|重新查|现在|后来|恢复|几次|成功率|成功日志', question))):
        return dict(pinned=previous)
    result = dict(limit=_number(count) if count else 10)
    if not 1 <= result['limit'] <= 100:
        raise evidence.EvidenceError('请指定最近 1 至 100 次执行。')
    today = business_now().date()
    if dates or day or days or week:
        if dates:
            try:
                start, end = (date(*map(int, d)) for d in (dates[0], dates[-1]))
            except ValueError:
                raise evidence.EvidenceError('请检查日期是否有效。') from None
        elif day:
            start = end = today - timedelta(days={'昨天':1, '昨日':1, '前天':2}.get(day, 0))
        else:
            length = _number(days) if days else 7
            if not 1 <= length <= 90:
                raise evidence.EvidenceError('请选择 1 至 90 天。')
            start, end = today - timedelta(days=length-1), today
        if not 0 <= (end - start).days < 90 or end == date.max:
            raise evidence.EvidenceError('请按时间先后指定不超过 90 天的日期范围。')
        result.update(start=start, end=end, limit=result['limit'] if count else 100, whole_period=not count)
    # Strip task names before calling plan, e.g. “失败与自动重试最近一次成功了吗”.
    statuses = next(((key,) for key in ('timed_out', 'interrupted', 'cancelled', 'skipped', 'missed')
                     if _LABEL[key] in question), ())
    if not statuses and _FAILURE.search(question):
        statuses = ('failed','timed_out','interrupted')
    if not statuses and re.search(r'(?:上一?次|最近一次|最近|最后一次)成功(?!了?吗|了没)', question):
        statuses = ('success',)
    explain = re.search(r'日志|log\b|原因|为什么|为何|怎么回事|哪一?行|排查|分析', question, re.I)
    stats_only = re.search('多少次|几次|成功率|失败率|平均|次数|统计', question) and not explain
    if stats_only:
        statuses = ()
    result.update(statuses=statuses, outside=bool(statuses and not count and 'start' not in result),
                  log=bool(statuses or explain))
    return result


def _run(row):
    run_id, status, created, payload = row
    record = json.loads(payload)
    result = dict(id=run_id, status=status, label=_LABEL[status], time=str(created)[:19])
    if record.get('start_time') and record.get('end_time'):
        try:
            elapsed = (business_time(record['end_time']) - business_time(record['start_time'])).total_seconds()
            result['seconds'] = round(max(0, elapsed), 3)
        except (TypeError, ValueError, AttributeError):
            pass
    if isinstance(record.get('retry_attempt'), int) and record['retry_attempt'] > 0:
        result['retry'] = record['retry_attempt']
    return result


def _history(pid, options):
    limit = options['limit']
    where = (" FROM wfs_executions WHERE pid=? "
             "AND status IN ('success','failed','timed_out','interrupted','cancelled','skipped','missed')")
    params = [pid]
    window = f'最近 {limit} 次'
    if 'start' in options:
        where += ' AND created_at>=? AND created_at<?'
        params.extend([options['start'], options['end'] + timedelta(days=1)])
        window = str(options['start'])
        if options['end'] != options['start']:
            window += ' 至 ' + str(options['end'])
    sql = 'SELECT run_id,status,created_at,payload' + where
    order = ' ORDER BY created_at DESC,run_id DESC LIMIT ?'
    statuses = options['statuses']
    with GaussDB() as db:
        rows = db.execute_query_sql(sql + order, params=tuple(params + [limit + 1]))
        recent = [_run(row) for row in rows[:limit]]
        counts = Counter(item['label'] for item in recent)
        aggregate = len(rows) > limit and options.get('whole_period')
        if aggregate:
            # A minute schedule can produce thousands of records. Keep payload reads bounded.
            groups = db.execute_query_sql('SELECT status,count(*)' + where + ' GROUP BY status', params=tuple(params))
            counts = Counter({_LABEL[key]:int(n) for key,n in groups})
        elif len(rows) > limit and 'start' in options:
            window += f'（仅最近 {limit} 次）'
        focus = next((item for item in recent if not statuses or item['status'] in statuses), None)
        extra = []
        if not focus and (options['outside'] or aggregate) and len(rows) > limit:
            clause = ' AND status IN (' + ','.join('?' for _ in statuses) + ')'
            extra = db.execute_query_sql(sql + clause + order, params=(*params, *statuses, 1))
            if extra:
                focus = _run(extra[0])
    total = sum(counts.values())
    stats = '、'.join(f'{key} {n} 次' for key,n in counts.items())
    summary = f'{window} · 已结束 {total} 次' + (f' · {stats}' if stats else '')
    if total:
        summary += f" · 成功率 {100 * counts['成功'] / total:.1f}%"
    durations = [r['seconds'] for r in recent if 'seconds' in r]
    if durations:
        scope = f'最近 {limit} 次中' if aggregate else ''
        summary += f' · {scope}平均耗时 {sum(durations)/len(durations):.3f} 秒（{len(durations)} 次有耗时）'
    shown = recent[:5]
    if focus and focus['status'] != 'success':
        later = next((r for r in recent if r['status'] == 'success'), None)
        if later and (extra or recent.index(later) < recent.index(focus)) and later not in shown:
            shown.append(later)
    if focus and focus not in shown:
        shown.append(focus)
    return dict(pid=pid, summary=summary, items=shown, focus=focus['id'] if focus else '',
                outside=bool(extra and not aggregate), log=bool(options['log'] and focus))


def _log(pid, run, identity):
    """Return only redacted text. Read one execution, never the task's current code."""
    run_id = run['id']
    if not evidence._ID.fullmatch(run_id):
        return '执行编号无效，未读取日志。'
    try:
        if run['status'] == 'success':
            page = operations.read_log(run_id, 'tail')
            record = page['record']
            if record.get('pid') != pid or record.get('run_id') != run_id or record.get('status') != 'success':
                return '记录不匹配，未使用日志。'
            text = page['content']
            if page['start_offset']:
                text = text.partition('\n')[2]
            tail = evidence.redact_text(text)
            return ('成功日志末尾节选\n' + '\n'.join(tail.splitlines()[-4:])[-420:]) if tail else '日志不可用或为空。'
        rows, record = evidence._failure(dict(run_id=run_id))
        if record.get('pid') != pid or record.get('run_id') != run_id or record.get('status') != run['status']:
            return '记录不匹配，未使用日志。'
        rows = ai_failure.annotate(evidence._bound(rows), record, identity)
        rows, meta = ai_failure.prepare(rows)
        from app.bootstrap.ai_prompts import compact_failure_parts
        parts = compact_failure_parts(rows)
        lines = [part[1] for part in parts if isinstance(part, list) and part[0] == '执行日志']
        # Preserve the exception even if a preceding stack frame is very long.
        result = [evidence._clip(evidence.redact_text(record.get('reason')), 130)]
        if record.get('log_truncated'):
            result.append('日志已截断')
        if lines:
            log = '\n'.join(lines)
            version = rows[0].get('failure_scope', {}).get('task_release')
            if version:
                marker = re.escape(f'/{pid}/releases/{version}/code/')
                log = re.sub(r"""(?:[A-Za-z]:)?/[^"'\n]*?""" + marker, '', log)
            result.append('日志节选\n' + log[-540:])
        else:
            result.append('日志不可用或为空，不能确定具体原因。')
        if meta['with_code']:
            result.append(rows[-1]['label'] + '\n' + rows[-1]['text'][:440])
        else:
            result.append('未取得执行版本源码。')
        return '\n'.join(filter(None, result))
    except (OSError, ValueError, KeyError):
        return '该执行日志已清理或不可用，无法核实原因。'


def collect(form, rows):
    options = form['runtime']
    identity = dict(username=form['owner'], role=form['role'])
    snapshots, sources = [], []
    size = len(form['sources'])
    for ref in form['sources']:
        pid = ref['pid']
        if 'pinned' in options:
            snapshot = next(r for r in options['pinned'] if r['pid'] == pid)
            snapshot = dict(snapshot, log=bool(snapshot['focus']))
        else:
            snapshot = _history(pid, options)
        snapshots.append(snapshot)
        lines = [snapshot['summary']]
        focus = None
        for i, run in enumerate(snapshot['items']):
            focused = run['id'] == snapshot['focus']
            if focused:
                focus = run
            prefix = '最新执行 ' if not i else ''
            if focused:
                prefix += '统计范围外的' if snapshot['outside'] else ''
                prefix += '本轮定位'
            detail = f"{prefix} {run['time']} {run['label']}"
            if 'seconds' in run:
                detail += f" {run['seconds']}秒"
            if run.get('retry'):
                detail += f" 第{run['retry']}次重试"
            if not snapshot['log'] or focused or i == 0:
                lines.append(detail)
        if not focus:
            lines.append('范围内没有匹配的执行记录，不能推断原因。')
        elif snapshot['log']:
            index = snapshot['items'].index(focus)
            later = next((r for r in snapshot['items'][:index] if r['status'] == 'success'), None)
            if later:
                lines.append('此后有成功执行，时间 ' + later['time'])
            lines.append('以下仅属于 ' + focus['time'] + ' 这一次执行。')
            lines.append(_log(pid, focus, identity))
        sources.append(dict(label=ref['name']+' · 平台执行记录（北京时间，按创建时间倒序）',
                            text=evidence._clip('\n'.join(lines), min(1350, 3000 // size))))
    # A complete snapshot replaces the list atomically for polling. Never archive raw log text.
    form['runs'] = snapshots
    for row in rows:
        if 'pid' not in row:
            sources.append(dict(label=row['label'], text=row['text'][-550:]))
    return evidence._bound(sources)
