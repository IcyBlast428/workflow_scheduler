"""Node-local artifact replication and mutually authenticated peer downloads."""
import argparse
import logging
import os
import ssl
import time

from flask import Flask, abort, request, send_file

from app.bootstrap.cluster_artifacts import DIGEST, Replica
from app.bootstrap.task_source import SourceError


def peer_app(replica):
    app = Flask(__name__, static_folder=None)

    @app.get('/run-logs/<day>/<run_id>')
    def run_log(day, run_id):
        from app.bootstrap.cluster_logs import peer_page
        try:
            offset = request.args.get('offset', 'tail')
            return peer_page(replica, day, run_id, offset if offset == 'tail' else int(offset))
        except (OSError, SourceError):
            abort(404)
        except ValueError:
            abort(400)

    @app.get('/blobs/<digest>')
    def blob(digest):
        if not DIGEST.fullmatch(digest):
            abort(404)
        try:
            stream = replica.open_blob(digest)
        except (OSError, SourceError):
            abort(404)
        try:
            response = send_file(stream, mimetype='application/octet-stream', etag=digest, conditional=False)
            response.content_length = os.fstat(stream.fileno()).st_size
            return response
        except BaseException:
            stream.close()
            raise
    return app


def serve(replica, bind):
    from gunicorn.app.base import BaseApplication

    class Server(BaseApplication):
        def load_config(self):
            for key, value in dict(bind=bind, worker_class='gthread', threads=4,
                                   certfile=replica.cert[0], keyfile=replica.cert[1],
                                   ca_certs=replica.ca, cert_reqs=ssl.CERT_REQUIRED).items():
                self.cfg.set(key, value)

        def load(self):
            return peer_app(replica)
    Server().run()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('serve', 'sync', 'once'))
    parser.add_argument('--bind', default='0.0.0.0:9443')
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    replica = Replica.configured()
    if args.command == 'serve':
        serve(replica, args.bind)
        return
    cursor = ''
    markers = None
    while True:
        try:
            cursor = replica.reconcile_page(cursor, strict=args.command == 'once')
            from app.bootstrap.cluster_logs import sweep_markers
            from app.bootstrap.operations import _directory
            if markers is None:
                markers = sweep_markers(_directory / 'logs')
            if args.command == 'once':
                for _ in markers:
                    pass
            elif next(markers, False) is False:
                markers = None
        except Exception:
            if args.command == 'once':
                raise
            logging.exception('产物清单暂不可用，稍后重试。')
            time.sleep(20)
            continue
        if not cursor:
            if args.command == 'once':
                return
            time.sleep(20)


if __name__ == '__main__':
    main()
