"""Only platform administrators can select where task evidence is sent."""
from flask import Blueprint, g, request

from app.bootstrap import ai_metrics, ai_provider
from app.bootstrap.global_vars import error_msg, success_msg

blueprint = Blueprint("ai_config", __name__)


@blueprint.before_request
def require_admin():
    if (getattr(g, "identity", {}) or {}).get("role") != "admin":
        return error_msg("仅管理员可管理模型接入。"), 403


@blueprint.errorhandler(ai_provider.SettingsConflict)
def conflict(error):
    return error_msg(str(error)), 409


@blueprint.errorhandler(ValueError)
def invalid(error):
    return error_msg(str(error)), 400


@blueprint.errorhandler(ai_provider.ProviderError)
def unavailable(error):
    return error_msg(str(error)), 503


@blueprint.get("/api/admin/ai-config")
def settings():
    return success_msg(ai_provider.public(ai_provider.saved()))


@blueprint.get("/api/admin/ai-config/context")
def context_window():
    version = {"revision": request.args.get("revision", type=int)} if "revision" in request.args else None
    result = ai_provider.saved_context(request.args.get("profile_id"), version)
    return success_msg(result), 200, {"Cache-Control": "no-store"}


@blueprint.get("/api/admin/ai-config/metrics")
def metrics():
    return success_msg(ai_metrics.summary()), 200, {"Cache-Control": "no-store"}


@blueprint.post("/api/admin/ai-config")
def save():
    return success_msg(ai_provider.save(request.get_json(silent=True)))


@blueprint.post("/api/admin/ai-config/test")
def test():
    return success_msg(ai_provider.probe(request.get_json(silent=True)))
