"""Bounded read-only operator attention list; notification addresses stay private."""
import datetime as dt
import json
import os
import shutil
from app.bootstrap.database import GaussDB
from app.bootstrap.global_vars import DATA_DIR
from app.bootstrap import operations, journal, issue_notes
from app.bootstrap.task_loader import discover_task_specs
from app.bootstrap.timebase import business_now, TIMEZONE_NAME


def _priority(item):
    key = item['key']
    if key in ('queue-unknown', 'alerts-unknown', 'scheduler-progress', 'queue-resource') or key.startswith('queue-backlog-'):
        return 0
    if key.startswith('cleanup-') or key in ('disk', 'journal', 'scheduled-recovery', 'downtime'):
        return 1
    if item.get('severity') == 'critical':
        return 2
    return 4 if key.startswith('run-') else 3


def snapshot(admin=False):
    now = business_now()
    state = operations.service_state()
    healthy = bool(state.get('ready') and state.get('heartbeat'))
    if healthy:
        healthy = (now-dt.datetime.fromisoformat(state['heartbeat'])).total_seconds() < 120
    issues = []
    def add(key, title, message, **extra):
        issues.append(dict(key=key, title=title, message=message, **extra))
    scheduler_message = '正常' if healthy else '心跳异常或尚未就绪'
    progress = state.get('progress', {})
    if progress.get('status') in ('degraded', 'unavailable'):
        healthy = False
        scheduler_message = progress['message']
        add('scheduler-progress', '调度线程异常', scheduler_message)
    specs = {spec['pid']:spec for spec in discover_task_specs()}
    from app.bootstrap.operational_policy import all_tasks,TASK_DEFAULT
    task_policies=all_tasks()
    with GaussDB() as db:
        from app.bootstrap.running_state import runnings
        for run_id, pid in runnings.cleanup_tasks().items():
            add('cleanup-'+run_id, pid+' · 进程清理待确认', '该任务暂缓再次启动，后台会复查进程。', pid=pid, run_id=run_id)
        for pid, count, incident, opened in db.execute_query_sql(
                'SELECT s.pid,s.failed_times,i.incident,i.opened_at FROM wfs_job_stats s '
                'LEFT JOIN wfs_alert_incidents i ON i.pid=s.pid WHERE s.failed_times>0 '
                'ORDER BY s.failed_times DESC,s.pid'):
            policy = task_policies.get(pid, TASK_DEFAULT)
            if pid not in specs or count < policy['failure_warn']:
                continue
            high = count >= policy['failure_high']
            detail = f'已连续失败 {count} 次。'
            if policy['failure_pause'] and count >= policy['failure_limit']:
                detail += f"上次失败后暂停自动启动 {policy['cooldown_minutes']} 分钟，随后仅允许一次恢复验证。"
            add(('critical-' if high else 'warning-') + pid,
                (specs[pid].get('task_name') or pid) + (' · 严重连续失败' if high else ' · 连续失败提醒'),
                detail, pid=pid, severity='critical' if high else 'warning',
                **({'scope': (incident, opened)} if incident else {'observe': True}))
        applications = db.execute_query_sql("SELECT pid,status,message,version,updated_at FROM wfs_config_application WHERE status<>'applied' ORDER BY updated_at DESC,pid LIMIT 101")
        runs = db.execute_query_sql("SELECT run_id,pid,status,payload FROM wfs_executions WHERE (status IN ('running','queued') OR (status IN ('failed','timed_out','interrupted','skipped','missed') AND created_at>=?)) ORDER BY created_at DESC,run_id DESC LIMIT 101", params=(now-dt.timedelta(hours=24),))
        dialect = db.dialect
        for pid,status,message,revision,updated in applications:
            if pid in specs:
                add('config-'+pid, (specs[pid].get('task_name') or pid)+' · 配置未生效', message or '等待调度器应用配置。', pid=pid, scope=(revision, status, updated))
        for run_id,pid,status,payload in runs[:100]:
            record = json.loads(payload)
            began = record.get('start_time') or record['created_at']
            age = max(0,(now-dt.datetime.fromisoformat(began)).total_seconds())
            if status in ('running','queued') and age < task_policies.get(pid,TASK_DEFAULT)['slow_minutes']*60:
                continue
            title = {'failed':'执行失败','timed_out':'执行超时','interrupted':'重启中断','skipped':'已跳过','missed':'错过调度','running':'长时间执行','queued':'长时间等待'}.get(status,status)
            ongoing = status in ('running', 'queued')
            add('run-'+run_id, (record.get('task_name') or pid)+' · '+title, (record.get('reason') or f'已持续 {int(age//60)} 分钟')[:400], pid=pid,run_id=run_id,time=record.get('end_time') or began,
                active=ongoing, scope=status if ongoing else None)
        if admin:
            alerts = dict(db.execute_query_sql("SELECT status,COUNT(*) FROM wfs_notifications WHERE status IN ('failed','unknown','pending') GROUP BY status"))
            if alerts.get('unknown'): add('alerts-unknown','通知需要核对',f"{alerts['unknown']} 条发送结果不明，请先核对接收情况。",member_count=alerts['unknown'])
            if alerts.get('failed'): add('alerts-failed','通知发送失败',f"{alerts['failed']} 条通知发送失败。",member_count=alerts['failed'])
            if alerts.get('pending'): add('alerts-pending','通知等待发送',f"{alerts['pending']} 条通知在等待发送。",member_count=alerts['pending'])
    if admin:
        from app.bootstrap.execution_requests import queue_status
        from app.bootstrap import downtime, schedule_spool
        if downtime.needs_review():
            add('downtime', '停机漏调检查不完整', '请检查调度服务日志、计划快照和数据库，并核对停机期间的任务。')
        if schedule_spool.has_backlog():
            add('scheduled-recovery', '自动计划等待补交', '请核对数据库、恢复目录和加密密钥。超过启动期限的计划不会补跑。')
        queue=queue_status();counts=queue['counts']
        backlog=queue.get('backlog', {})
        if backlog.get('warning'):
            # Keep the current incident visible even when many individual tasks failed.
            key = 'queue-backlog-' + (backlog.get('incident', {}).get('id') or 'initial')
            add(key, '执行队列积压预警', backlog['warning'], severity='critical')
        elif counts.get('pending'):
            add('queue-pending','任务等待派发',f"{counts['pending']} 个请求等待执行。"+(queue['reason'] or '按名额与启动间隔依次派发。'),member_count=counts['pending'])
        if queue.get('resource_reason'):
            add('queue-resource', '资源保护已暂缓新启动', queue['resource_reason'],
                **({'scope': queue['resource_incident']} if queue.get('resource_incident') else {}))
        if counts.get('expired') or counts.get('rejected'):
            add('queue-expired', '计划未能启动',
                f"最近 24 小时 {counts.get('expired',0)} 个请求等待超时、{counts.get('rejected',0)} 个计划被拒绝。请在执行队列中核对。",
                member_count=counts.get('expired', 0) + counts.get('rejected', 0), window_end=queue.get('as_of'))
        if counts.get('unknown'):
            add('queue-unknown','执行请求需要核对',f"{counts['unknown']} 个请求派发结果不明，不会自动重放。",member_count=counts['unknown'])
        health = journal.health(operations._directory)
        if health['pending_writes']: add('journal','执行记录等待处理',f"{health['pending_writes']} 条记录尚未完成数据库补写或自动重试登记。",scope=health['oldest_pending'])
        free = shutil.disk_usage(DATA_DIR).free // 1024**2
        if free < int(os.environ.get('WFS_MIN_FREE_MB','100'))*5: add('disk','数据空间不足',f'剩余空间 {free} MiB，请检查版本与日志占用。')
    for pid,spec in specs.items():
        if spec.get('error') or spec.get('main_file_error'):
            add('invalid-'+pid,(spec.get('task_name') or pid)+' · 配置异常',str(spec.get('error') or spec.get('main_file_error'))[:400],pid=pid,observe=True)
    due=[pid for pid,spec in specs.items() if task_policies.get(pid,TASK_DEFAULT)['expected_by'] and spec.get('schedule_enabled') and now.strftime('%H:%M')>=task_policies[pid]['expected_by']]
    completed=set()
    with GaussDB() as db:
        for offset in range(0,len(due),200):
            group=due[offset:offset+200]
            rows=db.execute_query_sql('SELECT DISTINCT pid FROM wfs_run_history WHERE state=0 AND end_time>=? AND pid IN ('+','.join('?' for _ in group)+')',params=(now.replace(hour=0,minute=0,second=0,microsecond=0),*group))
            completed.update(row[0] for row in rows)
    for pid in due:
        if pid not in completed:
            add('deadline-'+str(now.date())+'-'+pid,(specs[pid].get('task_name') or pid)+' · 今日尚未完成',
                '期望在 '+task_policies[pid]['expected_by']+' 前成功完成，请核对执行记录与业务数据。',pid=pid)
    issues.sort(key=_priority)
    page = issue_notes.attach(issues, admin, str(now-dt.timedelta(hours=24)))
    for item in page:
        item.setdefault('active', True)
    return {'scheduler':{'healthy':healthy,'message':scheduler_message},'database':dialect,
            'timezone':TIMEZONE_NAME,'issues':page,'truncated':len(runs)>100 or len(applications)>100 or len(issues)>100}
