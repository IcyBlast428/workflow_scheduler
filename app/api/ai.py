"""Authenticated, on-demand analysis; ordinary platform requests never contact an LLM."""
from flask import Blueprint, g, request

from app.api.operations import _forward
from app.bootstrap import ai_assistant, ai_evidence, ai_provider
from app.bootstrap.ai_jobs import analyses, BusyError, ModelCooldown, model_destination
from app.bootstrap.ai_prompts import is_inkling
from app.bootstrap.global_vars import error_msg, success_msg
from app.bootstrap.snapshot_cache import cached

blueprint = Blueprint('ai_analysis', __name__)
FIELDS = {
    'failure': {'run_id'}, 'description': {'pid'}, 'optimization': {'pid', 'file'}, 'release': {'pid', 'version'},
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
    reanalyze = deep = False
    if kind == 'failure' and not lookup_only:
        reanalyze = body.pop('reanalyze', False)
        deep = body.pop('deep', False)
        if type(reanalyze) is not bool or type(deep) is not bool or (deep and not reanalyze):
            return error_msg('重新分析参数无效。'), 400
    if not isinstance(kind, str) or kind not in FIELDS or body.keys() - FIELDS[kind] - {'kind'}:
        return error_msg('不支持的分析类型或参数。'), 400
    form = {key: value for key, value in body.items() if key != 'kind'}
    if any(type(v) not in (str, int) or len(str(v)) > (512 if key == 'file' else 500) for key, v in form.items()):
        return error_msg('分析参数格式或长度不正确。'), 400
    try:
        ai_evidence.authorize(kind, form, g.identity)
        profile = ai_provider.active_profile(allow_disabled=lookup_only)
        if profile is None:
            if lookup_only:
                return success_msg({'status': 'missing'})
            return error_msg('AI 尚未启用，请联系管理员。'), 503
        if deep:
            if not is_inkling(profile):
                return error_msg('当前模型不支持 Inkling-2 深度诊断。'), 400
            form['_deep'] = True
        if kind == 'docs' and 'question' in form:
            form['question'] = ai_evidence.redact_text(str(form['question']))
        # Directory review can involve many files. Queue the immutable release
        # stamp and let the single worker open its source once, after deduplication.
        evidence = ai_evidence.quick_lookup_evidence(kind, form) if lookup_only or kind == 'optimization' else None
        if evidence is None:
            evidence = ai_evidence.build_evidence(kind, form, g.identity)
        result = analyses.submit(kind, form, evidence, profile, g.identity['username'],
                                 lookup_only=lookup_only, reanalyze=reanalyze)
        if (lookup_only and result['status'] == 'missing' and profile.get('precompute')
                and kind == 'optimization' and 'file' not in form and evidence and evidence[0].get('source_version')):
            result['retry_after'] = 30
        return success_msg(result), (200 if lookup_only or result['status'] == 'done' else 202)
    except ai_evidence.EvidenceError as exc:
        return error_msg(str(exc)), exc.status
    except ModelCooldown as exc:
        headers = {'Retry-After': str(exc.retry_after)} if exc.retry_after else {}
        return error_msg(str(exc)), 503, headers
    except ai_provider.ProviderError as exc:
        return error_msg(str(exc)), 503
    except BusyError as exc:
        return error_msg(str(exc)), 429


@blueprint.route('/api/ai/assistant', methods=['GET', 'POST'])
def assistant():
    if request.content_length and request.content_length > 8192:
        return error_msg('请求过长。'), 413
    forwarded = _forward()
    if forwarded is not None:
        return forwarded
    try:
        if request.method in ('GET', 'HEAD'):
            data = ai_assistant.catalog(g.identity, analyses.assistant_activity(), request.args.get('history') != '0')
            try:
                profile = ai_provider.active_profile()
                data['precompute'] = bool(profile and profile.get('precompute'))
                data['model'] = profile['model'] if profile else ''
            except ai_provider.ProviderError:
                data.update(model='', precompute=False)
            return success_msg(data)
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return error_msg('请求无效。'), 400
        if body.get('action') == 'delete':
            ai_assistant.remove(g.identity, body.get('chat_id'))
            return success_msg({'deleted': True})
        kind, form, rows = ai_assistant.prepare(body, g.identity)
        profile = ai_provider.active_profile()
        if not profile:
            return error_msg('AI 未启用，仍可查阅已有知识和历史对话。'), 503
        result = analyses.submit(kind, form, rows, profile, g.identity['username'])
        return success_msg(result), 202
    except ai_evidence.EvidenceError as exc:
        return error_msg(str(exc)), exc.status
    except ai_provider.ProviderError as exc:
        return error_msg(str(exc)), 503
    except BusyError as exc:
        return error_msg(str(exc)), 429


@blueprint.get('/api/ai/review-files')
def review_files():
    forwarded = _forward()
    if forwarded is not None:
        return forwarded
    try:
        files = ai_evidence.optimization_files({'pid': request.args.get('pid')}, g.identity)
    except ai_evidence.EvidenceError as exc:
        return error_msg(str(exc)), exc.status
    return success_msg(files), 200, {'Cache-Control': 'no-store'}


@blueprint.get('/api/ai/status')
def model_status():
    forwarded = _forward()
    if forwarded is not None:
        return forwarded
    try:
        profile = ai_provider.active_profile()
    except ai_provider.ProviderError:
        return success_msg({'status': 'unavailable'}), 200, {'Cache-Control': 'no-store'}
    result = analyses.model_status(profile) if profile else {'status': 'disabled'}
    if result['status'] == 'ready' and request.args.get('verify') == '1':
        if not cached(('ai-connectivity', model_destination(profile)), 8,
                      lambda: ai_provider.model_reachable(profile), mutable=False, revision=profile['revision']):
            result = {'status': 'unavailable', 'retry_after': 8}
    return success_msg(result), 200, {'Cache-Control': 'no-store'}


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
        if kind in ('chat', 'knowledge'):
            ai_assistant.authorize(form, g.identity)
        elif kind == 'generation_test':
            if g.identity['role'] != 'admin':
                return error_msg('仅管理员可查看模型测试结果。'), 403
        else:
            ai_evidence.authorize(kind, form, g.identity)
    except ai_evidence.EvidenceError as exc:
        return error_msg(str(exc)), exc.status
    return success_msg(result)
