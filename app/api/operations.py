"""Task details, execution inspection, configuration history and administration."""
import json
import logging
import os
import shutil
from flask import Blueprint, request, g
from werkzeug.security import generate_password_hash
from app.bootstrap.database import GaussDB
from app.bootstrap.global_vars import success_msg, error_msg
from app.api.responses import saved_schedule, task_failure
from app.bootstrap.operations import list_runs, read_log
from app.bootstrap import task_description
from app.bootstrap.schedule_config import describe_schedule, load_schedule, save_schedule, record_application
from app.bootstrap.task_loader import discover_task_specs
from app.bootstrap.task_source import SourceError, list_source, read_source
from app.bootstrap.permissions import ROLES
from app.bootstrap.timebase import business_time
from app.settings import AUTH_ADMIN_USERNAME
blueprint = Blueprint('operations', __name__)
_TASK_HISTORY_QUERIES = {
    'versions': (
        'SELECT version,changed_at,changed_by FROM wfs_config_versions WHERE pid=? ORDER BY version DESC LIMIT 20',
        'changed_at',
    ),
    'audit': (
        'SELECT actor,action,outcome,created_at FROM wfs_audit WHERE target=? ORDER BY created_at DESC LIMIT 20',
        'created_at',
    ),
}

@blueprint.get('/api/taskinfo/matrix-recent')
def recent_execution_matrix():
    # The task list only needs completed history for one visible page. Keep
    # these indexed reads on the Web worker, outside the scheduler and its cache.
    if 'ids[]' in request.args:
        from app.api.task.views import MAX_PAGE_SIZE, _shared_runtime, _view_specs
        from app.bootstrap.recent_execution_matrix import snapshot
        ids = request.args.getlist('ids[]')
        if len(ids) > MAX_PAGE_SIZE or not all(ids):
            return error_msg('任务编号为空或超过单页上限。'), 400
        requested = set(ids)
        specs = [spec for spec in _view_specs(_shared_runtime()) if spec.get('pid') in requested]
        return success_msg(snapshot(10, specs=specs))
    forwarded = _forward()
    if forwarded is not None:
        return forwarded
    from app.bootstrap.recent_execution_matrix import response
    try:
        scope = (g.identity['username'], g.identity['role'])
        return success_msg(response(request.args.get('limit', '25'), request.args.get('cursor'), scope))
    except ValueError as exc:
        return (error_msg(str(exc)),400)

def _business_rows(rows, field):
    """Keep database wall times explicit; Flask would label naive values as GMT."""
    return [
        {**row, field: business_time(row[field]).isoformat(' ', timespec='seconds')}
        if row.get(field) is not None else dict(row)
        for row in rows
    ]


def _task_history(db, pid, section):
    query, date_field = _TASK_HISTORY_QUERIES[section]
    rows = db.execute_query_sql(query, params=(pid,), return_json=True)
    return _business_rows(rows, date_field)

@blueprint.get('/api/taskinfo/matrix')
def execution_matrix():
    forwarded = _forward()
    if forwarded is not None:
        return forwarded
    from app.bootstrap.execution_matrix import cached_snapshot
    try:
        scope = (g.identity['username'], g.identity['role'])
        return success_msg(cached_snapshot(request.args.get('date'), request.args.get('cursor'), scope))
    except ValueError as exc:
        return (error_msg(str(exc)), 400)

def _forward():
    from app.api.task.views import _scheduler_control_enabled, _proxy_scheduler_resource
    if _scheduler_control_enabled():
        return _proxy_scheduler_resource(request.path)

def _apply(pid, data):
    from app.bootstrap.core import aps_start
    version = data.get('version', 0)
    # save_schedule already committed. A missing application receipt must never
    # turn an acknowledged revision into a prompt to resubmit the same change.
    try:
        record_application(pid, version, 'pending')
        try:
            aps_start(task_pid=pid, action='refresh')
        except Exception as exc:
            data['application'] = {'status': 'failed', 'message': str(exc)}
            record_application(pid, version, 'failed', str(exc))
        else:
            record_application(pid, version, 'applied')
            data['application'] = {'status': 'applied', 'message': ''}
    except Exception:
        logging.getLogger(__name__).exception('application receipt unavailable for %s revision %s', pid, version)
        data['application'] = {'status': 'unknown', 'message': '配置已保存，应用结果待核对。'}
    return data

@blueprint.get('/api/taskinfo/owners')
def task_owner_options():
    if not request.args.get('pid'):
        return error_msg('缺少任务编号。'), 400
    forwarded = _forward()
    if forwarded is not None:
        return forwarded
    from app.bootstrap.owner_directory import OwnerDirectoryUnavailable, owner_options
    try:
        return success_msg(owner_options())
    except OwnerDirectoryUnavailable as exc:
        return error_msg(str(exc)), 503


@blueprint.route('/api/taskinfo/description', methods=['GET', 'POST'])
def edit_task_description():
    forwarded = _forward()
    if forwarded is not None:
        return forwarded
    from app.bootstrap.task_access import for_task
    from app.shared.errors import PackageError
    form = request.get_json(silent=True) or {}
    pid = form.get('pid') if request.method == 'POST' else request.args.get('pid')
    spec = next((item for item in discover_task_specs() if item['pid'] == pid), None)
    if not spec:
        return error_msg('任务不存在。'), 404
    capabilities = for_task(g.identity, pid, spec.get('group_name'))
    if request.method != 'POST':
        return success_msg(task_description.describe(spec, capabilities))
    if not task_description.can_edit(capabilities):
        return error_msg('当前账户没有编辑此任务说明的权限。'), 403
    try:
        return success_msg(task_description.save_manual(pid, form.get('code_version'),
                                                        form.get('revision'), form.get('text')))
    except PackageError as exc:
        return error_msg(str(exc)), exc.status


@blueprint.get('/api/taskinfo/detail')
def task_detail():
    forwarded = _forward()
    if forwarded is not None:
        return forwarded
    pid = request.args.get('pid')
    spec = next((item for item in discover_task_specs() if item['pid'] == pid), None)
    if not spec:
        return (error_msg('task not found'), 404)
    section = request.args.get('section', 'full')
    if section in _TASK_HISTORY_QUERIES:
        with GaussDB() as db:
            return success_msg(_task_history(db, pid, section))
    if section not in ('summary', 'full'):
        return error_msg('未知的任务详情分栏。'), 400
    full = section == 'full'
    from app.extensions import scheduler
    from app.bootstrap.running_state import runnings
    records = list_runs(pid, limit=50 if full else 8)
    job = scheduler.get_job(pid)
    next_time = getattr(job, 'next_run_time', None)
    from app.bootstrap.task_access import for_task
    capabilities = for_task(g.identity, pid, spec.get('group_name'))
    description = task_description.describe(spec, capabilities)
    result = {
        'permissions': capabilities,
        'pid': pid, 'task_name': spec.get('task_name') or spec.get('folder_name') or pid,
        'description': description['text'], 'task_description': description,
        'current_version': spec.get('task_release', ''),
        'configuration_error': str(spec.get('error') or spec.get('main_file_error') or '')[:400],
        'schedule': load_schedule(pid) if full and not (spec.get('error') or spec.get('main_file_error'))
            else describe_schedule(spec, spec.get('config_record')),
        'runs': records,
        'diagnostics': {
            'active': runnings.count(), 'capacity': int(os.environ.get('WFS_MAX_ACTIVE_RUNS', '20')),
            'next_run_time': str(next_time or ''),
            'last_not_started': next((item for item in records if item['status'] in ('skipped', 'missed')), None),
        },
    }
    with GaussDB() as db:
        notifications = db.execute_query_sql('SELECT id,channel,status,attempts,message,created_at FROM wfs_notifications WHERE pid=? ORDER BY created_at DESC LIMIT ?', params=(pid, 20 if full else 3), return_json=True)
        result['notifications'] = _business_rows(notifications, 'created_at')
        if full:
            for section in _TASK_HISTORY_QUERIES:
                result[section] = _task_history(db, pid, section)
    return success_msg(result)

@blueprint.post('/api/taskinfo/batch')
def batch_tasks():
    forwarded = _forward()
    if forwarded is not None:
        return forwarded
    from app.bootstrap.coordination import serialized_configuration
    from app.bootstrap.core import aps_start
    from app.bootstrap.schedule_config import set_schedule_enabled
    from app.bootstrap.running_state import ignores, runnings
    from app.bootstrap.operations import audit
    from app.extensions import scheduler
    form = request.get_json(silent=True) or {}
    if not isinstance(form, dict):
        return (error_msg('批量操作请求格式无效。'), 400)
    ids, action = (form.get('ids'), form.get('action'))
    if not isinstance(ids, list) or not 1 <= len(ids) <= 100 or any((not isinstance(pid, str) for pid in ids)) or (len(set(ids)) != len(ids)) or (action not in ('pause', 'start')):
        return (error_msg('请选取 1 至 100 个任务，并选择暂停或启用。'), 400)

    @serialized_configuration
    def apply():
        specs = {spec['pid']: spec for spec in discover_task_specs()}
        preview = []
        for pid in ids:
            spec = specs.get(pid)
            if not spec or spec.get('error') or spec.get('main_file_error') or (not spec.get('schedule_configured')):
                raise ValueError('任务不存在、配置异常或尚未设置调度：' + pid)
            schedule = load_schedule(pid)
            preview.append({'pid': pid, 'name': spec.get('task_name') or spec['folder_name'], 'version': schedule['version'], 'active': runnings.count(pid), 'enabled': schedule['enabled']})
        if form.get('preview', False):
            return {'preview': preview, 'action': action}
        versions = form.get('versions')
        if not isinstance(versions, dict) or any((versions.get(item['pid']) != item['version'] for item in preview)):
            raise RuntimeError('预览后配置已变化，请重新预览再操作。')
        results = []
        for item in preview:
            pid = item['pid']
            try:
                set_schedule_enabled(pid, action == 'start', actor=g.identity['username'])
                if action == 'pause':
                    ignores.add(pid)
                    if scheduler.get_job(pid):
                        scheduler.remove_job(pid)
                else:
                    ignores.remove(pid)
                    aps_start(task_pid=pid, action='start')
                saved = load_schedule(pid)
                record_application(pid, saved['version'], 'applied')
                results.append({'pid': pid, 'ok': True})
                audit(g.identity['username'], 'batch_' + action, pid)
            except Exception as exc:
                results.append({'pid': pid, 'ok': False, 'message': str(exc)})
                record_application(pid, load_schedule(pid)['version'], 'failed', str(exc))
                audit(g.identity['username'], 'batch_' + action, pid, 'failed', str(exc))
        return {'results': results}
    try:
        return success_msg(apply())
    except ValueError as exc:
        return (error_msg(str(exc)), 400)
    except RuntimeError as exc:
        return (error_msg(str(exc)), 409)

@blueprint.get('/api/admin/runtime')
def runtime_health():
    forwarded = _forward()
    if forwarded is not None:
        return forwarded
    from app.bootstrap import operations, journal
    from app.bootstrap.run_summary import coverage
    from app.bootstrap.runtime_metrics import diagnostics
    from app.bootstrap.execution_health import execution_health
    with GaussDB() as db:
        alerts = db.execute_query_sql('SELECT status,COUNT(*) FROM wfs_notifications GROUP BY status')
        summary = coverage(db)
    performance = diagnostics()
    health = execution_health()
    directory = operations._directory
    usage = shutil.disk_usage(directory)
    return success_msg({'journal': journal.health(directory), 'maintenance': operations.service_state(), 'summary': summary, 'alerts': dict(alerts), 'free_mb': usage.free // 1024 // 1024, 'metrics': performance['metrics'], 'performance': performance, 'execution_health': health})

@blueprint.get('/api/taskinfo/attention')
def attention():
    forwarded = _forward()
    if forwarded is not None:
        return forwarded
    from app.bootstrap.attention import snapshot
    from app.bootstrap.snapshot_cache import cached
    admin = g.identity['role'] == 'admin'
    return success_msg(cached(('attention', admin), 10, lambda: snapshot(admin)))

@blueprint.get('/api/admin/storage')
def package_storage():
    forwarded = _forward()
    if forwarded is not None:
        return forwarded
    from app.bootstrap.version_storage import snapshot
    try:
        return success_msg(snapshot(int(request.args.get('keep', 20))))
    except (ValueError, OSError) as exc:
        return (error_msg(str(exc)), 400)

@blueprint.get('/api/taskinfo/runs')
def runs():
    forwarded = _forward()
    return forwarded if forwarded is not None else success_msg(list_runs(request.args.get('pid'), request.args.get('limit', 50)))

@blueprint.get('/api/taskinfo/source')
def task_source():
    forwarded = _forward()
    if forwarded is not None:
        return forwarded
    pid = request.args.get('pid')
    spec = next((item for item in discover_task_specs() if item['pid'] == pid), None)
    if not spec:
        return (error_msg('任务不存在。'), 404)
    try:
        filename = request.args.get('file')
        if filename is None:
            result = list_source(spec, request.args.get('dir', ''), request.args.get('offset', 0))
        else:
            result = read_source(spec, filename)
        return success_msg({**result, 'release': spec.get('task_release', ''), 'entry': spec.get('main_file', '')})
    except SourceError as exc:
        return (error_msg(str(exc)), exc.status)
    except OSError:
        return (error_msg('任务目录暂时无法读取。'), 503)

@blueprint.get('/api/taskinfo/run')
def run_detail():
    forwarded = _forward()
    if forwarded is not None:
        return forwarded
    from app.bootstrap.failure_evidence import failure_evidence
    offset = request.args.get('offset', 0)
    try:
        page = read_log(request.args.get('run_id'), offset)
    except (ValueError, OSError) as exc:
        return (error_msg(str(exc)), 404)
    try:
        evidence = failure_evidence(page, offset)
    except (OSError, ValueError, KeyError, TypeError):
        evidence = None  # Evidence can be absent from old or partially retained executions.
    if evidence is not None:
        page['failure_evidence'] = evidence
    return success_msg(page)

@blueprint.post('/api/taskinfo/restore')
def restore_configuration():
    forwarded = _forward()
    if forwarded is not None:
        return forwarded
    payload = request.get_json(silent=True) or {}
    if not isinstance(payload, dict) or payload.get('version') is None:
        return (error_msg('请重新打开配置历史再恢复。'), 400)
    pid = payload.get('pid')
    try:
        restore_version = int(payload.get('restore_version', 0))
    except (TypeError, ValueError):
        return (error_msg('配置版本无效。'), 400)
    with GaussDB() as db:
        rows = db.execute_query_sql('SELECT payload FROM wfs_config_versions WHERE pid=? AND version=?', params=(pid, restore_version))
    if not rows:
        return (error_msg('配置版本不存在。'), 404)
    form = json.loads(rows[0][0])
    form.setdefault('owner_ids', [])
    form.setdefault('owner', '')
    form.setdefault('owner_email_on_success', False)
    form.setdefault('owner_email_on_failure', False)
    form.update(version=payload.get('version'), updated_by=g.identity['username'])
    try:
        return saved_schedule(_apply(pid, save_schedule(pid, form)))
    except (ValueError, RuntimeError) as exc:
        return task_failure(exc, legacy_status=409)

@blueprint.get('/api/admin/audit')
def audit_log():
    with GaussDB() as db:
        rows = db.execute_query_sql('SELECT actor,action,target,outcome,details,created_at FROM wfs_audit ORDER BY created_at DESC LIMIT 100', return_json=True)
    return success_msg(_business_rows(rows, 'created_at'))

@blueprint.route('/api/admin/users', methods=['GET', 'POST'])
def users():
    if request.method == 'GET':
        with GaussDB() as db:
            rows = db.execute_query_sql('SELECT username,role,enabled FROM wfs_users ORDER BY username', return_json=True)
        return success_msg([{'username': AUTH_ADMIN_USERNAME, 'role': 'admin', 'enabled': 1, 'managed_by': 'environment'}] + rows)
    form = request.get_json(silent=True) or {}
    if not isinstance(form, dict):
        return (error_msg('账户信息无效。'), 400)
    username = str(form.get('username') or '').strip()
    role = form.get('role')
    password = form.get('password') or ''
    if not username or len(username) > 100 or username == AUTH_ADMIN_USERNAME or (not isinstance(role, str)) or (role not in ROLES):
        return (error_msg('用户名或角色无效；环境管理员不能在这里修改。'), 400)
    if username == g.identity['username']:
        return (error_msg('请由另一名管理员修改当前账户。'), 400)
    if password and (not isinstance(password, str) or not 12 <= len(password) <= 1024):
        return (error_msg('密码长度应为 12 至 1024 个字符。'), 400)
    with GaussDB() as db:
        db.begin_transaction()
        try:
            previous = db.execute_query_sql('SELECT password_hash FROM wfs_users WHERE username=?', params=(username,))
            if not previous and (not password):
                db.set_rollback()
                return (error_msg('新账户必须设置密码。'), 400)
            password_hash = generate_password_hash(password, method='scrypt') if password else previous[0][0]
            db.execute_sql('DELETE FROM wfs_users WHERE username=?', params=(username,))
            db.execute_sql('INSERT INTO wfs_users(username,password_hash,role,enabled) VALUES(?,?,?,?)', params=(username, password_hash, role, int(bool(form.get('enabled', True)))))
            db.set_commit()
        except Exception:
            db.set_rollback()
            raise
    return success_msg('账户已保存；权限和禁用状态立即生效。')

@blueprint.route('/api/admin/admission', methods=['GET', 'POST'])
def admission_control():
    forwarded = _forward()
    if forwarded is not None:
        return forwarded
    from app.bootstrap import admission, journal, operations
    try:
        if request.method == 'POST':
            form = request.get_json(silent=True) or {}
            saved = admission.set_maintenance(form.get('enabled'), form.get('revision'), form.get('reason', ''), g.identity['username'])
            from app.bootstrap.operations import audit
            audit(g.identity['username'], 'maintenance', 'platform', details=json.dumps(saved, ensure_ascii=False))
            g.audit_forwarded = True
        from app.bootstrap.running_state import runnings
        return success_msg({**admission.maintenance(), 'reserved': runnings.count(), 'active': [{k: r.get(k) for k in ('run_id', 'pid', 'task_name', 'status', 'start_time')} for r in journal.active(operations._directory)]})
    except ValueError as exc:
        return (error_msg(str(exc)), 400)
    except RuntimeError as exc:
        return (error_msg(str(exc)), 409)

@blueprint.route('/api/admin/task-connections', methods=['GET', 'POST'])
def task_connections():
    forwarded = _forward()
    if forwarded is not None:
        return forwarded
    from app.bootstrap import admission, connection_settings
    pid = request.args.get('pid', '')
    if not any((s['pid'] == pid for s in discover_task_specs())):
        return (error_msg('任务不存在。'), 404)
    try:
        if request.method == 'POST':
            saved = admission.save_grant(pid, request.get_json(silent=True) or {}, g.identity['username'])
            from app.bootstrap.operations import audit
            audit(g.identity['username'], 'task_connections', pid, details=json.dumps(saved, ensure_ascii=False))
            g.audit_forwarded = True
        return success_msg({'grant': admission.grant(pid), 'available': [{'id': p['id'], 'dialect': p['dialect']} for p in connection_settings.profiles().values() if p['id'] != 'platform']})
    except ValueError as exc:
        return (error_msg(str(exc)), 400)
    except RuntimeError as exc:
        return (error_msg(str(exc)), 409)
