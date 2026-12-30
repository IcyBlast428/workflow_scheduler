"""Machine-readable errors without changing legacy task clients' transport status."""
from flask import current_app, request

from app.bootstrap.global_vars import error_msg, success_msg
from app.shared.errors import ScheduleConflict, TaskNotFound

CONTRACT_HEADER = 'X-WFS-Error-Contract'
HTTP_ERRORS = {
    400: 'INVALID_REQUEST', 401: 'UNAUTHENTICATED', 403: 'FORBIDDEN', 404: 'NOT_FOUND',
    405: 'METHOD_NOT_ALLOWED', 409: 'CONFLICT', 413: 'PAYLOAD_TOO_LARGE', 429: 'RATE_LIMITED',
    500: 'INTERNAL_ERROR', 502: 'BAD_GATEWAY', 503: 'UNAVAILABLE', 504: 'GATEWAY_TIMEOUT',
}
STATUS = {code: status for status, code in HTTP_ERRORS.items()}
STATUS.update(VERSION_CONFLICT=409, OUTCOME_UNKNOWN=409, EXECUTION_REJECTED=409)


def failure(message, code='INVALID_REQUEST', *, legacy_status=None):
    status = STATUS[code]
    payload = dict(error_msg(message), error_code=code, http_status=status)
    if legacy_status is not None and request.headers.get(CONTRACT_HEADER) != '1':
        return payload, legacy_status
    return payload, status


def task_failure(exc, *, legacy_status=200):
    if isinstance(exc, ScheduleConflict):
        code = 'VERSION_CONFLICT'
    elif isinstance(exc, TaskNotFound):
        code = 'NOT_FOUND'
    elif isinstance(exc, (ValueError, TypeError, KeyError)):
        code = 'INVALID_REQUEST'
    elif isinstance(exc, RuntimeError):
        code = 'CONFLICT'
    else:
        code = 'UNAVAILABLE'
    return failure(str(exc), code, legacy_status=legacy_status)


def saved_schedule(data):
    # A new revision is already durable. Do not turn this into a failed save or
    # prompt clients to submit the same mutation again.
    payload = success_msg(data)
    status = (data.get('application') or {}).get('status')
    if status == 'failed':
        payload['outcome_code'] = 'SAVED_NOT_APPLIED'
    elif status == 'unknown':
        payload['outcome_code'] = 'SAVED_APPLICATION_UNKNOWN'
    return payload


def describe_error(response):
    """Backfill existing HTTP errors only. Never deserialize successful reads or files."""
    if (response.status_code < 400 or not response.is_json or response.is_streamed
            or response.direct_passthrough or response.headers.get('Content-Encoding')):
        return
    body = response.get_json(silent=True)
    if not isinstance(body, dict) or body.get('status') != 'failure' or 'error_code' in body:
        return
    status = response.status_code
    code = HTTP_ERRORS.get(status, 'INTERNAL_ERROR' if status >= 500 else 'INVALID_REQUEST')
    # During a rolling update an older control service may return a bare 409.
    # Preserve manual receipt verification and the schedule editor's reload action.
    if status == 409:
        code = {
            ('POST', '/api/taskinfo/call_task'): 'OUTCOME_UNKNOWN',
            ('PUT', '/api/taskinfo/schedule'): 'VERSION_CONFLICT',
        }.get((request.method, request.path), code)
    body.update(error_code=code, http_status=status)
    response.set_data(current_app.json.dumps(body))
