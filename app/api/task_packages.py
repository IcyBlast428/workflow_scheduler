"""Authenticated package administration and read-only release inspection."""
from flask import Blueprint, g, request, send_file, Response
import os
import requests
from urllib.parse import urljoin
from app.bootstrap.global_vars import success_msg, error_msg
from app.bootstrap import task_packages as packages
blueprint = Blueprint('task_packages', __name__)
BASE = '/api/taskinfo/packages'
STARTER_FIELDS = ('root', 'group', 'folder')
STARTER_HEADER = 'X-WFS-Task-Starter'

@blueprint.before_request
def guard_and_forward():
    if request.path == BASE + '/example' and any(key in request.args for key in STARTER_FIELDS):
        if not getattr(g, 'identity', None) or g.identity['role'] != 'admin':
            raise packages.PackageError('仅管理员可以下载带任务目录的示例。', 403)
        # 在转发前检查重复参数，避免代理将同名参数合并成一个值。
        if any(len(request.args.getlist(key)) != 1 or not request.args[key].strip() for key in STARTER_FIELDS):
            raise packages.PackageError('请各提供一次任务根目录、分类和任务目录。')
        g.starter_parts = tuple(request.args[key] for key in STARTER_FIELDS)
    if request.method not in ('GET', 'HEAD'):
        if request.content_length is None or request.content_length > 100000:
            return (error_msg('请求内容过大。'), 413)
        allowed = {name.strip() for name in os.environ.get('WFS_TASK_PUBLISHERS', '').split(',') if name.strip()}
        if allowed and g.identity['username'] not in allowed:
            return (error_msg('此账户未获得任务发布权限。'), 403)
    from app.api.task.views import _scheduler_control_enabled, _internal_auth_headers, WFS_SCHEDULER_CONTROL_URL
    if not _scheduler_control_enabled():
        return None
    g.audit_forwarded = True
    headers = _internal_auth_headers()
    arguments = {'params': request.args, 'timeout': 60}
    download_response = request.path.endswith(('/download', '/example'))
    if download_response:
        arguments['stream'] = True
    if request.method not in ('GET', 'HEAD'):
        arguments['json'] = request.get_json(silent=True)
    try:
        response = requests.request(request.method, urljoin(WFS_SCHEDULER_CONTROL_URL.rstrip('/') + '/', request.path.lstrip('/')), headers=headers, **arguments)
    except requests.RequestException:
        return (error_msg('调度服务暂时不可用，请稍后重试。'), 503)
    if response.headers.get('Content-Type', '').startswith('application/json'):
        with response:
            return (response.json(), response.status_code)
    if download_response and response.ok:
        allowed_headers = {'content-type', 'content-disposition'}
        if hasattr(g, 'starter_parts'):
            allowed_headers.add(STARTER_HEADER.lower())
        streamed = Response(response.iter_content(chunk_size=64 * 1024), status=response.status_code,
                            headers={key: value for key, value in response.headers.items()
                                     if key.lower() in allowed_headers})
        streamed.call_on_close(response.close)
        return streamed
    response.close()
    return (error_msg('调度服务返回了无效内容。'), 502)

@blueprint.errorhandler(packages.PackageError)
def package_error(exc):
    return (error_msg(str(exc)), exc.status)

@blueprint.get(BASE)
def index():
    pid = request.args.get('pid')
    try:
        before = request.args.get('before')
        return success_msg(packages.overview(pid, before=before) if before else packages.overview(pid))
    except packages.PackageError as exc:
        if exc.status == 404:
            return success_msg({'task': None, 'versions': []})
        raise

def _starter_prefix(root, group, folder):
    """Read the saved discovery rules only. Never fetch, reserve or publish a task."""
    import unicodedata
    from app.bootstrap import gitlab_updates as updates
    packages._name(group, '分类')
    packages._name(folder, '任务目录')
    directory = '/'.join((root, group, folder))
    try:
        config = updates.configuration()
        if root not in config['task_roots']:
            raise packages.PackageError('请选择当前 GitLab 设置中已保存的任务根目录。')
        if updates._path(directory) != directory or packages._path(directory) != directory:
            raise packages.PackageError('请使用规范的仓库相对路径。')
        # 避免 NTFS 的 .git 短名别名，以及解压时可能被忽略的不可见格式字符。
        if ('git~1' in root.casefold().split('/') or
                any(unicodedata.category(char) == 'Cf' for char in root)):
            raise packages.PackageError('任务根目录包含不适合解压的保留名称或不可见字符。')
    except updates.GitLabError as exc:
        raise packages.PackageError(str(exc), exc.status) from exc

    # 目录绑定优先，自动发现按最长匹配根目录分组。避免解压后覆盖已有任务或拆成多个任务。
    def overlaps(path):
        return updates._under(directory.casefold(), path.casefold()) or updates._under(path.casefold(), directory.casefold())

    if any(overlaps(item['path']) for item in config['tasks']):
        raise packages.PackageError('此目录与已有任务绑定重叠，请更换目录。', 409)
    if any(other != root and updates._under(other.casefold(), root.casefold()) and overlaps(other)
           for other in config['task_roots']):
        raise packages.PackageError('此目录与嵌套的任务根目录重叠，请更换根目录或分类。', 409)
    location = (group.casefold(), folder.casefold())
    if any((task['group_name'].casefold(), task['folder_name'].casefold()) == location
           for task in packages.registry().values()):
        raise packages.PackageError('该目录已有任务，请检查任务列表和回收站。', 409)
    return directory + '/'


@blueprint.get(BASE + '/example')
def example_package():
    import io
    import zipfile
    from pathlib import Path
    examples = {'outputs': 'file_output', 'nested': 'nested_report', **{name: 'feature_suite/' + name for name in ('report_flow', 'database_transaction', 'retry_once', 'business_backfill', 'queue_observer', 'business_connection')}}
    kind = request.args.get('kind', 'outputs')
    if kind not in examples:
        raise packages.PackageError('示例类型不存在。', 404)
    prefix = _starter_prefix(*g.starter_parts) if hasattr(g, 'starter_parts') else ''
    root = Path(__file__).resolve().parents[2] / 'examples/tasks' / examples[kind]
    result = io.BytesIO()
    # Extracted examples can have a 1980 timestamp that falls in 1979 in local time.
    with zipfile.ZipFile(result, 'w', compression=zipfile.ZIP_DEFLATED, strict_timestamps=False) as archive:
        for path in sorted(root.rglob('*')):
            if path.is_file() and (not path.is_symlink()) and ('__pycache__' not in path.parts) and (path.name != '.wfs-task.json'):
                name = prefix + path.relative_to(root).as_posix()
                if prefix and len(name) > 500:
                    raise packages.PackageError('示例文件的仓库路径超过 500 个字符，请缩短任务目录。')
                if prefix and packages._path(name) != name:
                    raise packages.PackageError('示例文件路径不规范，无法生成任务目录。')
                archive.write(path, name)
    result.seek(0)
    response = send_file(result, mimetype='application/zip', as_attachment=True, download_name=f'{kind}-task-example.zip')
    if prefix:
        response.headers[STARTER_HEADER] = '1'
    return response

@blueprint.get(BASE + '/preview')
def preview():
    return success_msg(packages.preview(request.args.get('pid'), request.args.get('version'), request.args.get('path')))

@blueprint.get(BASE + '/download')
def download():
    pid, version = (request.args.get('pid'), request.args.get('version'))
    result = packages.download(pid, version)
    try:
        return send_file(result, mimetype='application/zip', as_attachment=True, download_name=f'{pid}-{version[:8]}.zip')
    except Exception:
        result.close()
        raise

def _audit(action, pid, version=''):
    from app.bootstrap.operations import audit
    audit(g.identity['username'], 'package_' + action, pid, details=version)
    g.audit_forwarded = True

@blueprint.route(BASE + '/gitlab', methods=['GET', 'POST'])
def gitlab_tasks():
    from app.bootstrap import gitlab_tasks as tasks
    from app.bootstrap.gitlab_updates import GitLabError
    try:
        if request.method == 'GET':
            data = tasks.changes()
            if g.identity['role'] == 'maintainer':
                from app.bootstrap.task_access import for_task
                data['items'] = [i for i in data['items'] if 'publish' in for_task(g.identity, i['pid'], i.get('group_name'))]
            return success_msg(data)
        body = request.get_json(silent=True) or {}
        if not isinstance(body, dict):
            raise packages.PackageError('请求内容必须为对象。')
        actor = g.identity['username']
        if body.get('action') == 'stage':
            if 'pid' in body or 'task_id' in body:
                raise packages.PackageError('任务标识由平台生成，不可修改。')
            result = tasks.stage(body.get('id'), actor, body.get('configuration'))
        elif body.get('action') == 'delete':
            result = tasks.remove(body.get('id'), actor)
        elif body.get('action') == 'recover':
            if g.identity['role'] != 'admin':
                raise packages.PackageError('仅管理员可以恢复任务目录关联。', 403)
            result = tasks.recover(body.get('id'), actor)
        else:
            raise packages.PackageError('无效的 GitLab 任务操作。')
        _audit('gitlab_' + body['action'], result['pid'], result.get('version', ''))
        return success_msg(result)
    except GitLabError as exc:
        return (error_msg(str(exc)), exc.status)

@blueprint.post(BASE + '/action')
def action():
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        raise packages.PackageError('请求内容必须为对象。')
    pid, action = (body.get('pid'), body.get('action'))
    if not isinstance(pid, str) or not packages.IDENTIFIER.fullmatch(pid):
        raise packages.PackageError('请提供有效的任务编号。')
    version = body.get('version', '')
    actor = g.identity['username']
    if action == 'prepare':
        result = packages.prepare(pid, version, body.get('main_file', ''), body.get('requirements'))
    elif action in ('publish', 'rollback', 'trash', 'restore', 'rebuild'):
        revision = body.get('revision')
        if type(revision) is not int or revision < 1:
            raise packages.PackageError('请携带当前任务状态版本号。', 409)
        if action == 'rebuild':
            result = packages.rebuild(pid, version, revision, actor)
        elif action in ('publish', 'rollback'):
            result = packages.publish(pid, version, revision, actor, rollback=action == 'rollback',
                                      reason=body.get('reason', ''), expected_entry=body.get('expected_entry'))
        else:
            result = packages.recycle(pid, revision, actor, restore=action == 'restore')
    else:
        raise packages.PackageError('无效操作。')
    _audit(action, pid, result.get('version', version))
    return success_msg(result)
