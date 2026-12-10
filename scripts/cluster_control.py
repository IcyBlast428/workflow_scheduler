"""Run an active/standby platform replica. Only the elected instance serves traffic."""
import logging
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.bootstrap.scheduler_lease import renew


def main():
    if not os.environ.get('WFS_CLUSTER_NODES') or os.environ.get('WFS_SCHEDULER_HA') != 'true':
        raise SystemExit('Configure WFS_CLUSTER_NODES and WFS_SCHEDULER_HA=true.')
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    identity = uuid.uuid4().hex
    child = active_epoch = None
    try:
        while not stop.is_set():
            try:
                epoch = renew(identity)
            except Exception:
                logging.exception('Scheduler lease unavailable')
                epoch = None
            if child and (epoch != active_epoch or child.poll() is not None):
                if child.poll() is None:
                    child.terminate()
                child.wait()
                child = None
            if epoch is not None and child is None:
                active_epoch = epoch
                env = dict(os.environ, WFS_SCHEDULER_LEASE_OWNER=identity, WFS_SCHEDULER_EPOCH=str(epoch))
                child = subprocess.Popen([sys.executable, str(ROOT/'scripts/serve.py'),
                                          '--web-host', '0.0.0.0'], env=env)
            stop.wait(4)
    finally:
        if child and child.poll() is None:
            child.terminate()
            child.wait()


if __name__ == '__main__':
    main()
