import secrets
import time
from flask import request, session, g

from app.bootstrap.global_vars import error_msg
from app.bootstrap.auth_sessions import is_session_active
from app.bootstrap.permissions import READ_POSTS, identity, allowed
from app.bootstrap.operations import audit
from app.browser_support import reject_unsupported_browser
from app.api.responses import describe_error


PUBLIC_API_PATHS = {
    '/api/user/login',
    '/api/user/health',
    '/api/user/ready',
    '/api/integrations/gitlab/webhook',
}
WRITE_METHODS = {'POST', 'PUT', 'PATCH', 'DELETE'}


def init_middleware(app):
    """统一执行会话、角色和 CSRF 检查，并记录 API 耗时与操作审计。"""

    @app.before_request
    def print_request_info():
        g.request_started = time.monotonic()
        unsupported = reject_unsupported_browser(app)
        if unsupported is not None:
            return unsupported
        if request.method != 'OPTIONS' and request.path.startswith('/api') and 'favicon.ico' not in request.full_path:
            if request.path in PUBLIC_API_PATHS:
                return None
            # 先验证共享会话，再读取当前账户角色；数据库不可用时关闭受保护入口，
            # 不能退回仅相信 Cookie 的旧身份或默认管理员。
            try:
                active = is_session_active(session.get('sid'))
            except Exception:
                app.logger.exception('session validation unavailable')
                return error_msg('authentication service unavailable'), 503
            if not active:
                loginerr = error_msg()
                loginerr['code'] = 50008
                loginerr['message'] = 'session expired or missing'
                return loginerr, 401
            g.identity = identity()
            if not g.identity:
                session.clear()
                message = error_msg('账户已停用，请联系管理员。')
                message['code'] = 50008
                return message, 401
            if not allowed(request.path, request.method, g.identity['role']):
                return error_msg('当前账户没有此操作权限。'), 403
            # 角色权限与 CSRF 分别约束“谁能做”和“请求是否来自当前会话”，两者都要检查。
            if request.method in WRITE_METHODS:
                supplied = request.headers.get('X-CSRF-Token', '')
                expected = session.get('csrf_token', '')
                if not supplied or not expected or not secrets.compare_digest(supplied, expected):
                    return error_msg('invalid CSRF token'), 403
                if request.is_json and not isinstance(request.get_json(silent=True), dict):
                    return error_msg('请求内容必须为对象。'), 400

    def audit_write(resp):
        from app.bootstrap.runtime_metrics import measure
        payload = resp.get_json(silent=True) or {}
        body = request.get_json(silent=True) or {}
        payload = payload if isinstance(payload, dict) else {}
        body = body if isinstance(body, dict) else {}
        target = request.args.get('id') or request.args.get('pid') or body.get('pid') or body.get('username') or body.get('id') or ''
        with measure('api:audit'):
            audit(g.identity['username'], request.path, target,
                  'success' if payload.get('code') == 20000 else 'failed', payload.get('message', ''))
        from app.bootstrap.runtime_snapshot import publish
        try:
            with measure('api:publish'):
                publish()
        except Exception:
            app.logger.exception('runtime read model refresh deferred')

    @app.after_request
    def af_request(resp):
        """补充缓存/安全响应头，并审计有副作用的请求；不把请求正文整体写入日志。"""
        is_api = request.path.startswith('/api')
        try:
            if is_api:
                resp.headers['Cache-Control'] = 'no-store'
                describe_error(resp)
                # 转发给调度服务的写操作由实际处理方审计，避免 Web 再记一次。
                if (request.method in WRITE_METHODS
                        and request.path not in PUBLIC_API_PATHS
                        and request.path != '/api/user/logout'
                        and getattr(g, 'identity', None)
                        and not getattr(g, 'audit_forwarded', False)
                        and (request.method != 'POST' or request.path not in READ_POSTS)):
                    audit_write(resp)
            if request.path.startswith('/static/') and resp.status_code >= 400:
                resp.headers['Cache-Control'] = 'no-store'
            resp.vary.add('User-Agent')
            resp.headers['X-Content-Type-Options'] = 'nosniff'
            resp.headers['Referrer-Policy'] = 'same-origin'
            return resp
        finally:
            if is_api:
                from app.bootstrap.runtime_metrics import record
                # 包含审计与快照刷新。仅使用路由模板，避免记录路径参数。
                endpoint = request.url_rule.rule if request.url_rule else '/api/unknown'
                finished = time.monotonic()
                record('api:' + endpoint, 1000 * (finished - getattr(g, 'request_started', finished)))
