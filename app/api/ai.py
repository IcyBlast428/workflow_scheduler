"""Authenticated, on-demand analysis; ordinary platform requests never contact an LLM."""
from flask import Blueprint, g, request

from app.api.operations import _forward
from app.bootstrap import ai_evidence, ai_provider
from app.bootstrap.ai_jobs import analyses, BusyError
from app.bootstrap.global_vars import error_msg, success_msg

blueprint = Blueprint('ai_analysis', __name__)
FIELDS = {
    'failure': {'run_id'}, 'description': {'pid'}, 'optimization': {'pid'}, 'release': {'pid', 'version'},
    'matrix': {'limit', 'category'}, 'docs': {'question'},
}


@blueprint.post('/api/ai/jobs')
@blueprint.post('/api/ai/result')
def submit():
    lookup_only = request.path == '/api/ai/result'
    if request.content_length and request.content_length > 8192:
        return error_msg('分析请求过长。'), 413
    forwarded = _forward()
    if forwarded is not None:
        return forwarded
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return error_msg('分析请求必须是 JSON 对象。'), 400
    kind = body.get('kind')
    if not isinstance(kind, str) or kind not in FIELDS or body.keys() - FIELDS[kind] - {'kind'}:
        return error_msg('不支持的分析类型或参数。'), 400
    form = {key: value for key, value in body.items() if key != 'kind'}
    if any(type(v) not in (str, int) or len(str(v)) > 500 for v in form.values()):
        return error_msg('分析参数格式或长度不正确。'), 400
    try:
        ai_evidence.authorize(kind, form, g.identity)
        profile = ai_provider.active_profile()
        if profile is None:
            if lookup_only:
                return success_msg({'status': 'missing'})
            return error_msg('AI 尚未启用，请联系管理员。'), 503
        if kind == 'docs' and 'question' in form:
            form['question'] = ai_evidence.redact_text(str(form['question']))
        # Directory review can involve many files. Queue the immutable release
        # stamp and let the single worker open its source once, after deduplication.
        evidence = ai_evidence.quick_lookup_evidence(kind, form) if lookup_only or kind == 'optimization' else None
        if evidence is None:
            evidence = ai_evidence.build_evidence(kind, form, g.identity)
        result = analyses.submit(kind, form, evidence, profile, g.identity['username'], lookup_only=lookup_only)
        if (lookup_only and result['status'] == 'missing' and profile.get('precompute')
                and kind == 'optimization' and evidence and evidence[0].get('source_version')):
            result['retry_after'] = 30
        return success_msg(result), (200 if lookup_only or result['status'] == 'done' else 202)
    except ai_evidence.EvidenceError as exc:
        return error_msg(str(exc)), exc.status
    except ai_provider.ProviderError as exc:
        return error_msg(str(exc)), 503
    except BusyError as exc:
        return error_msg(str(exc)), 429


@blueprint.get('/api/ai/job')
def status():
    forwarded = _forward()
    if forwarded is not None:
        return forwarded
    entry = analyses.get(request.args.get('id', ''), g.identity['username'])
    if not entry:
        return error_msg('分析不存在或已过期，请重新发起。'), 404
    kind, form, result = entry
    try:
        # Capabilities may be revoked after a successful submission.
        ai_evidence.authorize(kind, form, g.identity)
    except ai_evidence.EvidenceError as exc:
        return error_msg(str(exc)), exc.status
    return success_msg(result)
