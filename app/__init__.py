import os


def create_app():
    from app.bootstrap.auxiliary_store import validate_backend
    from app.bootstrap.helpers import get_runtime_env

    current_env = os.environ.setdefault('WFS_ENV', get_runtime_env())
    validate_backend()
    from flask import Flask, request, send_from_directory
    from werkzeug.exceptions import HTTPException
    from flask_compress import Compress
    from app.extensions import ext_init
    from app.loggings import init_log
    from app.middleware import init_middleware
    from app.settings import env
    from app.urls import init_api
    from app.bootstrap.global_vars import error_msg
    print(" * current platform: {}".format("Windows" if os.name == "nt" else "Linux"))
    if current_env == 'production':
        print('\033[32m * reminder: current env is production, please use wsgi server\033[0m')
    else:
        print('\033[31m * warning: current env is development\033[0m')
    app = Flask(__name__, static_folder='./dist/static', template_folder='./dist')
    Compress(app)
    app.config.from_object(env.get(current_env))
    if not app.config['SECRET_KEY']:
        raise RuntimeError('WFS_SECRET_KEY must be configured')
    init_log()
    init_middleware(app=app)
    init_api(app=app)
    ext_init(app=app)

    def api_not_found():
        message = error_msg('api not found')
        message['code'] = 404
        return message, 404

    @app.errorhandler(405)
    def missing_api_route(error):
        # The GET-only SPA fallback must not make an unknown API look like a
        # real endpoint with the wrong method. Keep 405 for registered APIs.
        if request.path.startswith('/api/'):
            adapter = app.url_map.bind_to_environ(request.environ)
            for method in error.valid_methods or ():
                try:
                    rule, _ = adapter.match(method=method, return_rule=True)
                except HTTPException:
                    continue
                if rule.endpoint != 'index':
                    return error
            return api_not_found()
        return error

    @app.route('/', defaults={'path': ''})
    @app.route('/<path:path>')
    def index(path):
        if path in ('favicon.svg', 'favicon.ico'):
            return send_from_directory(os.path.join(app.root_path, 'dist'), path)
        if path.startswith('api/'):
            return api_not_found()
        # SPA entry points must always resolve the current build, including deep links.
        response = send_from_directory(os.path.join(app.root_path, 'dist'), 'index.html', conditional=False, etag=False)
        response.headers['Cache-Control'] = 'no-store, max-age=0'
        response.headers.pop('Last-Modified', None)
        return response

    return app
