"""Serve seeded GitLab-compatible source and package APIs for the local demo."""
import argparse
import base64
from hashlib import sha1, sha256
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from hmac import compare_digest
import io
import json
import os
from pathlib import Path
import re
import shutil
import ssl
import tempfile
from urllib.parse import parse_qs, unquote, urlsplit
import zipfile


PROJECT = 'workflow/demo-tasks'
BRANCH = 'main'
COMMIT = 'd' * 40
DIRECTORIES = ('jobs/demo/daily_report', 'jobs/demo/smoke_report')
API = '/api/v4/projects/' + PROJECT
PACKAGE = re.compile(re.escape(API + '/packages/generic/wfs-release/') + r'([a-f0-9]{64})/release\.zip')
RELAY = {'/internal/cluster/releases/catalog': 'GET', '/internal/cluster/releases/heartbeat': 'POST'}
TRANSFER = 128 * 1024
MAX_PACKAGE = 128 * 1024 ** 2
MAX_HEARTBEAT = 1536 * 1024
TASK = """import csv
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import socket

record = {
    'run_id': os.environ['WFS_RUN_ID'],
    'generated_at_utc': datetime.now(timezone.utc).isoformat(timespec='seconds'),
    'pod': socket.gethostname(),
}
output = Path('output')
output.mkdir(exist_ok=True)
with (output / 'report.csv').open('w', encoding='utf-8', newline='') as table:
    writer = csv.DictWriter(table, fieldnames=record)
    writer.writeheader()
    writer.writerow(record)
Path('summary.json').write_text(json.dumps(record, indent=2) + '\\n', encoding='utf-8')
print('Generated report.csv and summary.json', flush=True)
"""
FILES = {f'{directory}/{name}': content.encode('utf-8')
         for directory in DIRECTORIES
         for name, content in {'main.py': TASK, 'wfs-outputs.json': '["summary.json"]\n',
                               'README.md': '生成用于验证三节点同步的 CSV 和 JSON 报表。\n'}.items()}


def blob_id(content):
    return sha1(b'blob ' + str(len(content)).encode('ascii') + b'\0' + content).hexdigest()


class DemoServer(ThreadingHTTPServer):
    request_queue_size = 32

    def __init__(self, bind, packages, control):
        self.packages = packages
        self.control = control
        self.source = os.environ['WFS_DEMO_SOURCE_TOKEN']
        self.writer = os.environ['WFS_DEMO_REGISTRY_TOKEN']
        self.reader = os.environ['WFS_DEMO_REGISTRY_READER_TOKEN']
        if min(map(len, (self.source, self.writer, self.reader))) < 32:
            raise ValueError('Demo tokens must contain at least 32 characters.')
        super().__init__(bind, DemoRequest)


class DemoRequest(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def log_message(self, *_):
        pass

    def _reply(self, status, body, content_type='application/json'):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status, value):
        self._reply(status, json.dumps(value).encode())

    def _matches(self, header, *tokens):
        token = self.headers.get(header, '').encode()
        return any(compare_digest(token, expected.encode()) for expected in tokens)

    def _length(self, limit):
        raw = self.headers.get('Content-Length', '')
        if not re.fullmatch(r'[0-9]{1,12}', raw) or not 0 < int(raw) <= limit:
            self._json(413, {'message': 'Invalid body length'})
            return None
        return int(raw)

    def _relay(self, path):
        authorization = self.headers.get('Authorization', '')
        node = self.headers.get('X-WFS-Node', '')
        if not authorization.startswith('Bearer ') or not node:
            self._json(403, {'message': 'Node authentication required'})
            return
        headers = {'Authorization': authorization, 'X-WFS-Node': node}
        body = None
        if self.command == 'POST':
            length = self._length(MAX_HEARTBEAT)
            if length is None:
                return
            body = self.rfile.read(length)
            headers['Content-Type'] = 'application/json'
        connection = HTTPConnection(self.server.control.hostname, self.server.control.port, timeout=8)
        try:
            connection.request(self.command, path, body=body, headers=headers)
            response = connection.getresponse()
            content = response.read(MAX_HEARTBEAT * 2 + 1)
            if len(content) > MAX_HEARTBEAT * 2:
                raise OSError('Node response exceeded demo relay limit')
        except (OSError, HTTPException):
            self._json(503, {'message': 'Local control service unavailable'})
        else:
            self._reply(response.status, content, response.getheader('Content-Type', 'application/json'))
        finally:
            connection.close()

    def _repo(self, path, query):
        branch = {'name': BRANCH, 'commit': {'id': COMMIT}}
        if not path:
            return self._json(200, {'path_with_namespace': PROJECT, 'default_branch': BRANCH})
        if path == '/repository/branches':
            return self._json(200, [branch] if query.get('page', ['1']) == ['1'] else [])
        if path == '/repository/branches/' + BRANCH:
            return self._json(200, branch)
        if path == '/repository/tree' and query.get('ref', [BRANCH])[0] in (COMMIT, BRANCH):
            selected = query.get('path', [''])[0]
            return self._json(200, [
                {'id': blob_id(content), 'type': 'blob', 'mode': '100644', 'path': name,
                 'name': name.rsplit('/', 1)[-1]}
                for name, content in FILES.items() if not selected or name.startswith(selected + '/')
            ] if query.get('page', ['1']) == ['1'] else [])
        if path == '/repository/archive.zip' and query.get('sha') == [COMMIT]:
            selected = query.get('path', [''])[0]
            if selected in DIRECTORIES or not selected:
                stream = io.BytesIO()
                with zipfile.ZipFile(stream, 'w', zipfile.ZIP_DEFLATED) as archive:
                    for name, content in FILES.items():
                        if not selected or name.startswith(selected + '/'):
                            archive.writestr(f'demo-tasks-{COMMIT}/{name}', content)
                return self._reply(200, stream.getvalue(), 'application/zip')
        if path.startswith('/repository/blobs/'):
            blob, _, format_name = path.removeprefix('/repository/blobs/').partition('/')
            for content in FILES.values():
                if blob == blob_id(content):
                    if format_name == 'raw':
                        return self._reply(200, content, 'application/octet-stream')
                    if not format_name:
                        return self._json(200, {'encoding': 'base64', 'size': len(content),
                                                'content': base64.b64encode(content).decode()})
        if path == '/repository/compare' and query.get('from') == query.get('to') == [COMMIT]:
            return self._json(200, {'diffs': [], 'commits': []})
        if path == '/repository/merge_base' and query.get('refs[]') == [COMMIT, COMMIT]:
            return self._json(200, {'id': COMMIT})
        self._json(404, {'message': 'Demo source not found'})

    def _download(self, checksum):
        if not self._matches('DEPLOY-TOKEN', self.server.writer, self.server.reader):
            return self._json(401, {'message': 'Invalid registry token'})
        path = self.server.packages / f'{checksum}.zip'
        try:
            package = path.open('rb')
        except FileNotFoundError:
            return self._json(404, {'message': 'Package not found'})
        with package:
            self.send_response(200)
            self.send_header('Content-Type', 'application/zip')
            self.send_header('Content-Length', str(os.fstat(package.fileno()).st_size))
            self.end_headers()
            shutil.copyfileobj(package, self.wfile, TRANSFER)

    def do_GET(self):
        url = urlsplit(self.path)
        path = unquote(url.path)
        if path == '/health':
            return self._json(200, {'status': 'ready'})
        if RELAY.get(path) == 'GET' and not url.query:
            return self._relay(path)
        package = PACKAGE.fullmatch(path)
        if package:
            return self._download(package[1])
        if path == API or path.startswith(API + '/repository/'):
            if not self._matches('PRIVATE-TOKEN', self.server.source):
                return self._json(401, {'message': 'Invalid source token'})
            return self._repo(path[len(API):], parse_qs(url.query))
        self._json(404, {'message': 'Demo endpoint not found'})

    def do_POST(self):
        if RELAY.get(self.path) == 'POST':
            return self._relay(self.path)
        self._json(404, {'message': 'Demo endpoint not found'})

    def do_PUT(self):
        package = PACKAGE.fullmatch(unquote(urlsplit(self.path).path))
        if not package:
            return self._json(404, {'message': 'Demo package endpoint not found'})
        if not self._matches('DEPLOY-TOKEN', self.server.writer):
            return self._json(401, {'message': 'Invalid registry token'})
        remaining = self._length(MAX_PACKAGE)
        if remaining is None:
            return
        checksum = package[1]
        with tempfile.NamedTemporaryFile(dir=self.server.packages) as temporary:
            while remaining:
                chunk = self.rfile.read(min(remaining, TRANSFER))
                if not chunk:
                    return self._json(400, {'message': 'Incomplete package transfer'})
                temporary.write(chunk)
                remaining -= len(chunk)
            temporary.flush()
            try:
                with zipfile.ZipFile(temporary) as archive:
                    manifest = archive.getinfo('cluster-manifest.json')
                    if manifest.file_size > 4 * 1024 ** 2 or sha256(archive.read(manifest)).hexdigest() != checksum:
                        return self._json(400, {'message': 'Package digest does not match manifest'})
                os.link(temporary.name, self.server.packages / f'{checksum}.zip')
            except FileExistsError:
                return self._json(409, {'message': 'Package already exists'})
            except (KeyError, zipfile.BadZipFile):
                return self._json(400, {'message': 'Invalid package archive'})
        self._json(201, {'status': 'stored'})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cert', required=True)
    parser.add_argument('--key', required=True)
    parser.add_argument('--packages', type=Path, required=True)
    parser.add_argument('--control', required=True, type=urlsplit)
    parser.add_argument('--host', default='0.0.0.0')
    parser.add_argument('--port', default=9443, type=int)
    args = parser.parse_args()
    peer = args.control
    if (peer.scheme != 'http' or peer.port != 8008
            or not re.fullmatch(r'wfs-control\.[a-z0-9-]+\.svc(?:\.cluster\.local)?', peer.hostname or '')
            or peer.username or peer.password or peer.path or peer.query or peer.fragment):
        parser.error('Use the local demo control Service URL on port 8008.')
    args.packages.mkdir(parents=True, exist_ok=True)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.minimum_version = ssl.TLSVersion.TLSv1_2
    tls.load_cert_chain(args.cert, args.key)
    with DemoServer((args.host, args.port), args.packages, peer) as server:
        server.socket = tls.wrap_socket(server.socket, server_side=True)
        server.serve_forever()


if __name__ == '__main__':
    main()
