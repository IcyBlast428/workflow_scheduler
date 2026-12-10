"""Explicit task operation grants. Existing viewer/operator remain read-only.

Read-only task visibility follows the existing shared workspace model; these
are operation/code grants, not tenant isolation or an untrusted-code boundary.
"""
import json
from flask import request
from app.bootstrap import admission
CAPABILITIES = {'run', 'schedule', 'publish', 'view_code'}

def configuration(username):
    # 授权只在一次 HTTP 请求内复用，不能沿用调度策略的跨请求缓存，
    # 否则撤销权限后还可能短暂允许新的操作。
    from flask import has_request_context, g
    if has_request_context():
        cache = getattr(g, 'task_access_cache', None)
        if cache is None:
            cache = {}
            g.task_access_cache = cache
        if username in cache:
            return cache[username]
    value = admission.policy('access:' + username, {'revision': 0, 'tasks': [], 'groups': [], 'capabilities': []})
    if has_request_context():
        cache[username] = value
    return value

def save(username, form, actor):
    from app.bootstrap.permissions import user_record
    user = user_record(username)
    if not user or user['role'] != 'maintainer':
        raise ValueError('请先创建任务维护员账户。')
    from app.bootstrap.operational_policy import string_list
    tasks = string_list(form.get('tasks', []))
    groups = string_list(form.get('groups', []))
    caps = string_list(form.get('capabilities', []))
    if not set(caps) <= CAPABILITIES:
        raise ValueError('存在未知任务权限。')
    with admission.store() as db:
        db.execute('BEGIN')
        row = db.execute('SELECT payload FROM settings WHERE key=?', ('access:' + username,)).fetchone()
        revision = json.loads(row[0])['revision'] if row else 0
        if form.get('revision') != revision:
            raise RuntimeError('授权已变化，请刷新。')
        value = {'revision': revision + 1, 'tasks': tasks, 'groups': groups, 'capabilities': caps, 'actor': actor}
        db.replace('settings', ('key', 'payload'), ('access:' + username, json.dumps(value)))
    return value

def for_task(user, pid, group=None):
    if user['role'] == 'admin':
        return sorted(CAPABILITIES)
    if user['role'] != 'maintainer':
        return []
    value = configuration(user['username'])
    # 显式任务授权与分类授权取并集；没有命中授权时，默认无操作权限。
    if pid in value['tasks']:
        return value['capabilities']
    if group is None:
        from app.bootstrap.task_loader import discover_task_specs
        group = next((s.get('group_name') for s in discover_task_specs() if s['pid'] == pid), None)
        if group is None:
            from app.bootstrap.gitlab_tasks import changes
            group = next((i.get('group_name') for i in changes().get('items', []) if i['pid'] == pid), None)
    return value['capabilities'] if group in value['groups'] else []

def request_allowed(user):
    path, method = (request.path, request.method)
    body = request.get_json(silent=True) or {}
    body = body if isinstance(body, dict) else {}
    from app.bootstrap.permissions import VIEWER_GETS, VIEWER_POSTS
    if method in ('GET', 'HEAD') and path in VIEWER_GETS or (method == 'POST' and path in VIEWER_POSTS):
        return True
    pid = request.args.get('pid') or body.get('pid') or request.args.get('id')
    if path == '/api/taskinfo/placement' and method == 'PUT':
        target = body.get('pid')
        return isinstance(target, str) and 'schedule' in for_task(user, target)
    if path == '/api/taskinfo/description' and method == 'POST':
        from app.bootstrap.task_description import can_edit
        return isinstance(body.get('pid'), str) and can_edit(for_task(user, body['pid']))
    if path == '/api/taskinfo/ddl' and method in ('GET', 'HEAD'):
        return bool(set(for_task(user, pid)) & {'view_code', 'publish'})
    if path in ('/api/taskinfo/ddl', '/api/taskinfo/tags'):
        capability = 'view_code' if method in ('GET', 'HEAD') else 'publish'
    elif path == '/api/taskinfo/call_task':
        capability = 'run'
    elif path in ('/api/taskinfo/schedule', '/api/taskinfo/editTask', '/api/taskinfo/restore', '/api/taskinfo/owners'):
        capability = 'schedule'
    elif path == '/api/taskinfo/batch':
        # 批量操作逐项检查，不能用首项/任一项已获授权来放行整个请求。
        ids = body.get('ids')
        return isinstance(ids, list) and bool(ids) and all(('schedule' in for_task(user, i) for i in ids if isinstance(i, str))) and all((isinstance(i, str) for i in ids))
    elif path == '/api/taskinfo/source':
        capability = 'view_code'
    elif path.startswith('/api/taskinfo/packages'):
        capability = 'publish'
        if path.endswith('/gitlab'):
            if method in ('GET', 'HEAD'):
                return True
            from app.bootstrap.gitlab_tasks import changes
            item = next((i for i in changes()['items'] if i['id'] == body.get('id')), None)
            return bool(item and 'publish' in for_task(user, item['pid'], item.get('group_name')))
        if not pid:
            return False
    else:
        return False
    return isinstance(pid, str) and capability in for_task(user, pid)
