from app.bootstrap.timebase import business_time
# -*- coding=utf-8 -*-
from app.bootstrap.timebase import business_now

import datetime
import logging
import os
import re
import threading
from functools import wraps

from apscheduler.events import EVENT_JOB_ERROR, EVENT_JOB_MISSED, EVENT_JOB_MAX_INSTANCES
from configobj import ConfigObj

from app.bootstrap.global_vars import runnings, TASK_DIR, uuidhex, ignores,CONFIG_DIR
from app.bootstrap.task_loader import discover_task_specs
from app.bootstrap.schedule_config import SCHEDULER_TZ, apply_persisted_schedule, build_scheduler_trigger, record_application, expired_once
from app.extensions import scheduler
from app.bootstrap.execution import execute_py, kill_process
from app.bootstrap.database import GaussDB
from app.settings import FLASK_ENV
from app.bootstrap.operations import create_run, update_run, now, start_operations, mark_ready, audit
from app.bootstrap.operations import save_history
from app.bootstrap.execution_state import SKIPPED, MISSED

if FLASK_ENV == 'development':
    dev_ini = os.path.join(CONFIG_DIR, 'development.ini')
    config_base = ConfigObj(dev_ini, encoding='utf-8')
    dev_run_job = config_base.get('dev_run_job') or {}
    dev_run_job_pid = dev_run_job.get('pid')
    dev_run_all = dev_run_job.get('run_all')


# 手动任务提交后、真正进入 execute_py 前，名额由此表托管；
# 进入执行器后由执行器收尾，启动前错过窗口则由监听器释放，不能两边重复释放。
_manual_reservations = {}
_manual_lock = threading.Lock()
_configuration_lock = threading.RLock()


def serialized_configuration(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        with _configuration_lock:
            return function(*args, **kwargs)
    return wrapped


def execute_manual(*args, manual_job_id, run_id=None, limits=None, scheduled_time=None):
    with _manual_lock:
        _manual_reservations.pop(manual_job_id, None)
    return execute_py(*args, run_id=run_id, limits=limits,scheduled_time=scheduled_time)


def getReceiverList(receiver_str, send_type, connection) -> list:
    import pandas as pd
    cnname_list = []
    grpname_list = []
    individual_receiver_list = []
    group_receiver_list = []
    for match in re.finditer(r"(?P<cnname>[\u4e00-\u9fff]+)|(?P<grpname>[\w+]+)", receiver_str):
        if cnname := match.group("cnname"):
            cnname_list.append(cnname)
        if grpname := match.group("grpname"):
            grpname_list.append(grpname)
    if len(cnname_list) != 0:
        individual_formatted_clause = '\'' + '\',\''.join(cnname_list) + '\''
        individual_receiver_df = pd.read_sql_query(f"select {send_type} from immp_cfg_user_mail_sms where cnname in ({individual_formatted_clause});", connection)
        individual_receiver_list = individual_receiver_df[send_type].tolist()
    if len(grpname_list) != 0:
        group_formatted_clause = ' or '.join(["is_" + grpname + " = 1" for grpname in grpname_list])
        group_receiver_df = pd.read_sql_query(f"select {send_type} from immp_cfg_user_mail_sms where {group_formatted_clause};", con = connection)
        group_receiver_list = group_receiver_df[send_type].tolist()
    receiver_list = list(set(individual_receiver_list + group_receiver_list)) # list去重
    return receiver_list


# 监听系统日志
def my_listener(event):
    # 获取错误码
    warning_code = event.code
    # 任务id  pid
    job_id = event.job_id
    with _manual_lock:
        pending = _manual_reservations.pop(job_id, None)
    if pending is not None:
        reservation, run_id = pending
        runnings.remove(reservation)
        result = update_run(run_id, status='missed', state=MISSED, end_time=now(), reason='手动执行错过调度窗口，未启动。')
        save_history(result)
    # 报警信息
    warning_log = ""
    # 获取队列中的任务
    job = scheduler.get_job(job_id)
    job_name = job.name if job else job_id
    # 进程阻塞
    if warning_code == EVENT_JOB_MAX_INSTANCES:
        next_run_time = event.scheduled_run_times
        if next_run_time:
            warning_log = r'''Execution of job:{} next run at:{} CST skipped: maximum number of running instances 
            reached\n一般是由于运行所需的时间大于周期造成阻塞导致的问题,可以在配置文件中增加最大线程数MAX_INSTANCES'''.format(
                job_id, next_run_time[0])
    elif warning_code == EVENT_JOB_MISSED:
        warning_log = "APScheduler EVENT_JOB_MISSED"
    elif warning_code == EVENT_JOB_ERROR:
        warning_log = "APScheduler EVENT_JOB_ERROR"
    else:
        warning_log = "APScheduler报错码:{}".format(warning_code)

    if pending is None and warning_code in (EVENT_JOB_MAX_INSTANCES,EVENT_JOB_MISSED):
        times = getattr(event,'scheduled_run_times',None) or [getattr(event,'scheduled_run_time',None)]
        spec = next((spec for spec in discover_task_specs() if spec['pid']==job_id),None)
        if spec:
            for planned in times:
                run_id = create_run(job_id,job_name,group_name=spec['group_name'],folder_name=spec['folder_name'],dir_name=spec['dir_name'],
                                    scheduled_time=business_time(planned).isoformat(' ') if planned else '')
                skipped = warning_code==EVENT_JOB_MAX_INSTANCES
                record = update_run(run_id,status='skipped' if skipped else 'missed',state=SKIPPED if skipped else MISSED,end_time=now(),
                                    reason='此任务的并发名额已满，本次调度跳过。' if skipped else '错过允许的调度窗口，本次未执行。')
                save_history(record)

    sql = '''INSERT INTO wfs_schedule_history(id,pid,taskname,system_info,datetime_info)
             VALUES (?,?,?,?,?)'''
    with GaussDB() as db:
        db.execute_sql(
            sql = sql,
            params=(
                uuidhex(),
                job_id,
                job_name,
                warning_log,
                business_now(),
            )
        )


def parse_rules(rules, trigger=None):
    '''
    调度规则
    :param rules: ->config.ini配置文件规则: {'SECONDS': '10', 'MINUTES': '0', 'HOURS': '0', 'DAYS': '0', 'WEEKS': '0', 'START_DATE': '0'}
    :return: ->已配置的项{'seconds': 10}
    '''
    new_rules = {}
    for k, v in rules.items():
        config_name = k.lower()
        if v in ('', None):
            continue
        if trigger != 'cron' and v in ('0', 0):
            continue
        if v in ('last', 'LAST'):
            new_rules[config_name] = v.lower()
        else:
            try:
                new_rules[config_name] = int(v)
            except ValueError:
                if 'date' in config_name:
                    configtime = datetime.datetime.strptime(v, '%Y-%m-%d %H:%M:%S')
                    if configtime < business_now():
                        raise Exception('开始日期必须大于当前时间')
                new_rules[config_name] = v
    return new_rules


def _remove_scheduler_job(pid):
    if pid and scheduler.get_job(pid):
        scheduler.remove_job(pid)


def _ensure_listener_registered():
    try:
        scheduler.remove_listener(my_listener)
    except Exception:
        pass
    scheduler.add_listener(my_listener, EVENT_JOB_ERROR | EVENT_JOB_MISSED | EVENT_JOB_MAX_INSTANCES)


def _should_process_in_dev(pid):
    if os.environ.get('WFS_DEV_RUN_ALL', '').lower() in {'1', 'true', 'yes'}:
        return True
    if FLASK_ENV != 'development' or dev_run_all != 'false':
        return True
    if isinstance(dev_run_job_pid, list):
        return pid in dev_run_job_pid
    if isinstance(dev_run_job_pid, str):
        return pid == dev_run_job_pid
    return True


def _sync_job_stats(job_list, prune_missing=True):
    with GaussDB() as db:
        existing = {row[0] for row in db.execute_query_sql('SELECT pid FROM wfs_job_stats')}
        current = {row[0] for row in job_list}
        db.begin_transaction()
        try:
            if prune_missing:
                from app.bootstrap.task_packages import registry
                preserved = set(registry())
                for pid in existing - current:
                    if pid in preserved:
                        continue
                    db.execute_sql('DELETE FROM wfs_job_stats WHERE pid=?', params=(pid,))
            for pid, group, folder, name, enabled in job_list:
                if pid in existing:
                    db.execute_sql('UPDATE wfs_job_stats SET group_name=?,folder_name=?,task_name=?,scheduling_stat=? WHERE pid=?', params=(group,folder,name,enabled,pid))
                else:
                    db.execute_sql('INSERT INTO wfs_job_stats(pid,group_name,folder_name,task_name,scheduling_stat,failed_times) VALUES(?,?,?,?,?,0)', params=(pid,group,folder,name,enabled))
            db.set_commit()
        except Exception:
            db.set_rollback()
            raise

@serialized_configuration
def call_task_once(pid, actor='admin', context=None):
    """统一提交手动、补跑和队列派发；先占名额并记账，再交给实际执行器。

    调度上下文携带触发时快照，派发前仍检查当前启停与配置版本，
    避免管理员停用或修改计划后，排队的旧计划继续启动。
    """
    from app.bootstrap.admission import ensure_open
    ensure_open()
    context=context or {}
    specs = discover_task_specs(TASK_DIR)
    replay = context.get('replay_of')
    if replay:
        from app.bootstrap.execution_requests import historical_invocation
        from app.bootstrap.task_packages import task
        record = task(pid)
        if record.get('deleted_at') or record.get('pending'):
            raise ValueError('任务已删除或正在发布，请稍后核对。')
        entry, python = historical_invocation(pid, context)
        current = next((item for item in specs if item['pid'] == pid), {})
        specs = [dict(current, pid=pid, task_name=current.get('task_name') or record['task_name'],
                      group_name=record['group_name'], folder_name=record['folder_name'],
                      main_file_path=entry, python_executable=python, error=None, main_file_error='')]
    elif context.get('source') == 'trial' and context.get('version'):
        from app.bootstrap.task_packages import task, release, release_dir
        from app.bootstrap.task_loader import load_task_spec, resolve_main_file
        record, candidate = task(pid), release(pid, context['version'])
        if record.get('deleted_at') or record.get('pending'):
            raise ValueError('任务已删除或正在发布，请稍后核对。')
        root = release_dir(pid, candidate['version'])
        spec = load_task_spec(record['group_name'], record['folder_name'], root/'code', pid_override=pid)
        spec.update(pid=pid,task_name=record['task_name'],main_file=candidate['main_file'],
                    main_file_path=resolve_main_file(root/'code',candidate['main_file']),
                    main_file_error='',timeout_seconds=600)
        specs = [spec]
    for spec in specs:
        if spec.get('pid') != pid:
            continue
        if spec.get('error'):
            raise ValueError('invalid task config for {}: {}'.format(pid, spec.get('error')))
        if spec.get('main_file_error'):
            raise ValueError('task entry file is invalid for {}: {}'.format(pid, spec.get('main_file_error')))
        from app.bootstrap.operational_policy import load as operational_policy
        policy=operational_policy('task',pid)
        if context.get('source')=='scheduled':
            from app.bootstrap.admission import PlanCancelled
            if pid in ignores or not spec.get('schedule_enabled'):
                raise PlanCancelled('任务调度已停用，待执行计划已取消。')
            if (spec.get('config_record') or {}).get('version',0)!=context.get('schedule_revision',0):
                raise PlanCancelled('调度配置已改变，旧计划不再执行。')
            # Frozen invocation uses the code and limits selected at trigger time.
            fields=('main_file_path','pid','task_name','dir_name','timeout_seconds','group_name','folder_name','python_executable','max_instances')
            spec={**spec,**dict(zip(fields,context['scheduled_args'])),'schedule_form':context['scheduled_limits']}
        if (replay or context.get('source') in ('backfill','retry')) and not policy['idempotent']:
            raise ValueError('任务未声明可安全重复执行。')
        if context.get('version') and not replay:
            from app.bootstrap.task_packages import release, release_dir
            data=release(pid,context['version'])
            if data['status'] not in ('ready','applied'):
                raise ValueError('指定任务版本尚未检查通过。')
            spec=dict(spec,main_file_path=str(release_dir(pid,data['version'])/'code'/data['main_file']),
                      python_executable=str(release_dir(pid,data['version'])/data['python']))
        # claim 必须先于 create_run / add_job；每个后续失败分支都负责归还已占名额。
        reservation = runnings.claim(pid, spec.get('max_instances') or 1, spec.get('group_name',''))
        if reservation is None:
            from app.bootstrap.admission import CapacityUnavailable
            raise CapacityUnavailable(runnings.capacity_reason(pid,spec.get('max_instances') or 1,spec.get('group_name','')))
        manual_job_id = 'manual_{}_{}'.format(pid, uuidhex())
        history = {}
        if replay:
            history.update(replay_of=replay, expected_entry_sha256=context['entry_sha256'],
                           original_source=context['original_source'])
            if 'test_connections' in context:
                history['test_connections'] = context['test_connections']
        try:
            run_id = create_run(pid, spec.get('task_name') or spec.get('folder_name'), source=context.get('source','manual'), actor=actor,
                                parameters=context.get('parameters',policy['parameters']),business_date=context.get('business_date',''),
                                retry_attempt=context.get('retry_attempt',0),retry_of=context.get('retry_of',''),
                                requested_version=context.get('version',''),request_id=context.get('request_id',''),
                                scheduled_time=context.get('scheduled_time',''),queue_expires_at=context.get('expires_at') or str(business_now()+datetime.timedelta(seconds=operational_policy('dispatch')['max_wait_seconds'])),
                                dir_name=spec.get('dir_name'), group_name=spec.get('group_name'), folder_name=spec.get('folder_name'),
                                **history)
        except Exception:
            runnings.remove(reservation)
            raise
        with _manual_lock:
            _manual_reservations[manual_job_id] = (reservation, run_id)
        try:
            scheduler.add_job(
                func=execute_manual,
                trigger='date',
                run_date=business_now(),
                args=[
                    str(spec.get('main_file_path')),
                    pid,
                    spec.get('task_name'),
                    spec.get('dir_name'),
                    600 if replay and context.get('source') == 'trial' else spec.get('timeout_seconds') or 0,
                    spec.get('group_name') or '',
                    spec.get('folder_name') or '',
                    spec.get('python_executable') or '',
                    spec.get('max_instances') or 1,
                    reservation,
                ],
                id=manual_job_id,
                kwargs={'manual_job_id': manual_job_id, 'run_id': run_id, 'limits': spec.get('schedule_form') or {}},
                name='Manual run: {}'.format(spec.get('task_name') or pid),
                replace_existing=False,
                max_instances=1,
                misfire_grace_time=60,
            )
        except Exception:
            with _manual_lock:
                _manual_reservations.pop(manual_job_id, None)
            runnings.remove(reservation)
            update_run(run_id, status='interrupted', state=-1, end_time=now(), reason='Could not enqueue execution.')
            raise
        return run_id
    if context.get('source')=='scheduled':
        from app.bootstrap.admission import PlanCancelled
        raise PlanCancelled('任务已删除或不可用，旧计划不再执行。')
    raise ValueError('task not found: {}'.format(pid))


def _rule_int(rules, key):
    try:
        return int((rules or {}).get(key) or 0)
    except (TypeError, ValueError):
        return 0


def _interval_seconds(rules):
    return (
        _rule_int(rules, 'WEEKS') * 7 * 24 * 60 * 60
        + _rule_int(rules, 'DAYS') * 24 * 60 * 60
        + _rule_int(rules, 'HOURS') * 60 * 60
        + _rule_int(rules, 'MINUTES') * 60
        + _rule_int(rules, 'SECONDS')
    )


@serialized_configuration
def aps_start(task_pid=None, action='refresh'):
    """
    扫描任务目录、合并数据库配置，并把可运行任务注册到 APScheduler。
    :param task_pid: 全任务扫描为 None，否则只处理指定 PID
    :param action: refresh/start/reload 等任务控制动作
    """
    if task_pid is None:
        # 全量启动先恢复中断的发布，再据注册表重建调度；单任务刷新不能执行全局恢复。
        from app.bootstrap.task_packages import recover
        recover()
        start_operations()
        from app.bootstrap.system_metrics import cpu_monitor_snapshot
        cpu_monitor_snapshot()
    from app.bootstrap.task_loader import invalidate_task_cache
    invalidate_task_cache()
    job_list = []
    matched_target = task_pid is None
    discovered_pids = set()

    logging.getLogger(__name__).info('begin to run aps_start pid={} action={}'.format(task_pid, action))
    for spec in discover_task_specs(TASK_DIR):
        pid = spec.get('pid')
        if pid:
            discovered_pids.add(pid)

        if task_pid and pid != task_pid:
            continue
        if task_pid and pid == task_pid:
            matched_target = True
            _remove_scheduler_job(pid)

        if not pid:
            continue
        if task_pid is None and not _should_process_in_dev(pid):
            continue

        if spec.get('error'):
            message = 'invalid task config for {}: {}'.format(pid, spec.get('error'))
            logging.getLogger(__name__).warning(message)
            _remove_scheduler_job(pid)
            if spec.get('config_record'):
                record_application(pid, spec['config_record'].get('version',1), 'failed', message)
            if task_pid == pid:
                raise ValueError(message)
            continue

        # 读取前端持久化的调度策略，覆盖任务目录中的默认推断。
        spec = apply_persisted_schedule(spec)
        version = (spec.get('config_record') or {}).get('version',0)
        if spec.get('schedule_enabled') and pid in ignores:
            ignores.remove(pid)

        job_list.append([
            pid,
            spec.get('group_name'),
            spec.get('folder_name'),
            spec.get('task_name'),
            spec.get('raw_start', 'false'),
        ])

        if pid in ignores:
            _remove_scheduler_job(pid)
            if spec.get('schedule_configured'):
                record_application(pid, version, 'applied')
            continue

        if spec.get('main_file_error'):
            logging.getLogger(__name__).warning('invalid task entry for %s: %s', pid, spec.get('main_file_error'))
            _remove_scheduler_job(pid)
            record_application(pid, version, 'failed', spec.get('main_file_error'))
            if task_pid == pid:
                raise ValueError('task entry file is invalid for {}: {}'.format(pid, spec.get('main_file_error')))
            continue

        if not spec.get('schedule_configured'):
            _remove_scheduler_job(pid)
            if task_pid == pid and action == 'start':
                raise ValueError('task {} has no schedule strategy yet'.format(pid))
            continue

        should_start = spec.get('start_enabled') or action == 'start'
        if not should_start:
            _remove_scheduler_job(pid)
            record_application(pid, version, 'applied')
            continue
        if scheduler.get_job(pid):
            record_application(pid, version, 'applied')
            continue

        try:
            raw_rules = spec.get('schedule_rules')
            if raw_rules is None:
                raw_rules = {}
            # Opt-in stable offsets are applied by the durable queue, without
            # changing the configured trigger or its recorded planned time.
            trigger = build_scheduler_trigger(spec.get('trigger'), raw_rules)
            if expired_once(trigger):
                # DateTrigger returns its old timestamp again when re-created.
                # Refresh/restart must never replay a completed single-run plan.
                record_application(pid, version, 'applied')
                continue
            # execute_py 负责子进程与资源限制；此处只注册触发与当次限制，
            # _schedule_revision 留给派发时核对，不能在派发时用新版本覆盖旧计划的版本。
            scheduler.add_job(
                func=execute_py,
                trigger=trigger,
                args=[
                    str(spec.get('main_file_path')),
                    pid,
                    spec.get('task_name'),
                    spec.get('dir_name'),
                    spec.get('timeout_seconds') or 0,
                    spec.get('group_name') or '',
                    spec.get('folder_name') or '',
                    spec.get('python_executable') or '',
                    spec.get('max_instances') or 1,
                ],
                name=spec.get('task_name') or pid,
                kwargs={'limits': {**(spec.get('schedule_form') or {}),'_schedule_revision':version}},
                replace_existing=True,
                max_instances=spec.get('max_instances') or 1,
                coalesce=True,
                id=pid,
                misfire_grace_time=int((spec.get('schedule_form') or {}).get('misfire_grace_seconds', 600)),
            )
            scheduler.resume_job(pid)
            record_application(pid, version, 'applied')
        except Exception as exc:
            logging.getLogger(__name__).warning('failed to register job %s: %s', pid, exc)
            _remove_scheduler_job(pid)
            record_application(pid, version, 'failed', str(exc))
            if task_pid == pid:
                raise

    if task_pid and not matched_target:
        raise ValueError('task not found: {}'.format(task_pid))

    if task_pid is None:
        for job in scheduler.get_jobs():
            if str(job.id).startswith('manual_'):
                continue
            if job.id not in discovered_pids:
                scheduler.remove_job(job.id)

    _ensure_listener_registered()
    logging.getLogger(__name__).info("lens(job_list):" + str(len(job_list)))
    # 单任务刷新只同步当前 PID，不能用局部 job_list 删除其他任务的统计行。
    _sync_job_stats(job_list, prune_missing=(task_pid is None))
    if task_pid is None:
        mark_ready()
        from app.bootstrap.runtime_snapshot import start
        start()
    logging.getLogger(__name__).info('end to run aps_start pid={} action={}'.format(task_pid, action))
