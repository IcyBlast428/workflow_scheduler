"""Keep this node's immutable task releases in sync with the control plane."""
import argparse
from contextlib import contextmanager
import logging
import os
from pathlib import Path
import re
import sys
import threading
import time
from urllib.parse import urlsplit

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.bootstrap.cluster_bundle import prepare_cache, verify_cached
from app.bootstrap.cluster_node_metrics import NodeResourceSampler

log = logging.getLogger('cluster-node')


class Node:
    def __init__(self):
        self.base = os.environ['WFS_CLUSTER_CONTROL_URL'].rstrip('/')
        parsed = urlsplit(self.base)
        if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError('WFS_CLUSTER_CONTROL_URL must use HTTPS')
        self.base += '/internal/cluster/releases'
        self.http = requests.Session()
        self.http.headers.update({'X-WFS-Node': os.environ['WFS_CLUSTER_NODE_NAME'],
                                  'Authorization': 'Bearer ' + os.environ['WFS_CLUSTER_NODE_TOKEN']})
        self.http.verify = os.environ.get('WFS_CLUSTER_CA') or True
        self.cache = Path(os.environ['WFS_CLUSTER_CACHE']).resolve()
        self.session = None
        self.verified = {}
        self.resources = NodeResourceSampler(os.getenv('WFS_CLUSTER_STATS_CGROUP'))

    def call(self, path, body=None):
        with self.http.request('GET' if body is None else 'POST', self.base + path, json=body,
                               timeout=(5, 30), allow_redirects=False) as response:
            if response.status_code == 409:
                self.session = None
            if response.status_code != 200:
                raise RuntimeError(f'Control plane returned {response.status_code}')
            return response.json()

    def heartbeat(self, **body):
        return self.call('/heartbeat', {**body, 'resources': self.resources.sample()})

    @contextmanager
    def keep_ready(self, ready):
        """Retain existing execution capacity during slow downloads and wheel installs."""
        finished = threading.Event()
        snapshot = {'session': self.session, 'ready': list(ready)}
        def refresh():
            while not finished.wait(10):
                try:
                    self.heartbeat(**snapshot)
                except Exception:
                    log.warning('Could not refresh node heartbeat during installation', exc_info=True)
                    if self.session is None:
                        return
        thread = threading.Thread(target=refresh, daemon=True)
        thread.start()
        try:
            yield
        finally:
            finished.set()
            thread.join()

    def sync(self):
        if self.session is None:
            self.session = self.heartbeat(register=True)['session']
        items = self.call('/catalog')['items']
        ready = []
        missing = []
        live = {i['digest'] for i in items}
        self.verified = {key: value for key, value in self.verified.items() if key in live}
        for item in items:
            checksum = item['digest']
            if not re.fullmatch(r'[a-f0-9]{64}', checksum):
                raise ValueError('Invalid bundle identifier')
            root = self.cache / checksum
            previous, checked = self.verified.get(checksum, (None, 0))
            recently_checked = (previous == item['generation'] and time.monotonic() - checked < 300 and
                                (root / 'cluster-manifest.json').is_file())
            if recently_checked or verify_cached(root, checksum):
                if not recently_checked:
                    self.verified[checksum] = (item['generation'], time.monotonic())
                ready.append({'digest': checksum, 'generation': item['generation']})
            else:
                self.verified.pop(checksum, None)
                missing.append(item)
        self.heartbeat(session=self.session, ready=ready)
        for item in missing:
            checksum = item['digest']
            try:
                with self.keep_ready(ready):
                    prepare_cache(self.cache / checksum, checksum)
            except Exception:
                log.exception('Cannot prepare release %s', checksum)
                continue
            ready.append({'digest': checksum, 'generation': item['generation']})
            self.verified[checksum] = (item['generation'], time.monotonic())
            self.heartbeat(session=self.session, ready=ready)
        return len(ready) == len(items)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--once', action='store_true')
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    node = Node()
    from scripts.serve import instance_lock
    with instance_lock(node.cache), node.http:
        while True:
            try:
                done = node.sync()
            except Exception:
                log.exception('Node synchronization deferred')
                done = False
            if args.once:
                return 0 if done else 1
            time.sleep(10)


if __name__ == '__main__':
    sys.exit(main())
