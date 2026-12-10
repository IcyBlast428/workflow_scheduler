"""Machine endpoints with per-node credentials; exposed by a TLS ingress."""
from flask import Blueprint, abort, request
from app.bootstrap import cluster_releases
from app.bootstrap.task_packages import PackageError

blueprint = Blueprint('cluster_releases', __name__, url_prefix='/internal/cluster/releases')


@blueprint.before_request
def authorize_node():
    header = request.headers.get('Authorization', '')
    if not header.startswith('Bearer ') or not cluster_releases.authenticated(request.headers.get('X-WFS-Node'), header[7:]):
        abort(403)


@blueprint.get('/catalog')
def catalog():
    return {'items': cluster_releases.catalog()}


@blueprint.post('/heartbeat')
def heartbeat():
    if request.content_length is None or request.content_length > 1536 * 1024:
        abort(413)
    body = request.get_json()
    if not isinstance(body, dict):
        abort(400)
    try:
        session = cluster_releases.node_record(request.headers['X-WFS-Node'], body)
    except PackageError as exc:
        return {'error': str(exc)}, exc.status
    return {'session': session}
