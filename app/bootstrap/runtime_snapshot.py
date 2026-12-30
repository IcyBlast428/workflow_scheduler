"""Same-host read model: Web workers read status without occupying control threads."""
import datetime as dt
import json
import logging
from pathlib import Path
import os
import threading
import time

from app.bootstrap.global_vars import DATA_DIR
from app.bootstrap.snapshot_cache import cached
from app.bootstrap.timebase import business_now

logger = logging.getLogger(__name__)
_publish_lock = threading.Lock()
_start_lock = threading.Lock()
_started = False
MAX_AGE_SECONDS = 15
TASK_DESCRIPTION_MAX_AGE_SECONDS = 30


def snapshot_path():
    return Path(DATA_DIR) / 'runtime-state.json'


def read_snapshot():
    """Return a shared read-only snapshot. Always recheck readiness and age."""
    try:
        path = snapshot_path()
        stat = path.stat()
        # The scheduler replaces the file atomically. Concurrent readers on one
        # Web worker share the parse until the next publication.
        value = cached('runtime-state', MAX_AGE_SECONDS, lambda: json.loads(path.read_text(encoding='utf-8')),
                       mutable=False, copy_result=False, revision=(path, stat.st_ino, stat.st_mtime_ns, stat.st_size))
        age = (business_now() - dt.datetime.fromisoformat(value['published_at'])).total_seconds()
        if value.get('schema') == 1 and 0 <= age <= MAX_AGE_SECONDS and value['service']['ready']:
            return value
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def publish():
    from app.settings import WFS_ENABLE_SCHEDULER
    if not WFS_ENABLE_SCHEDULER or not _publish_lock.acquire(blocking=False):
        return
    try:
        from app.bootstrap.runtime_query import event_snapshot
        from app.bootstrap.operations import service_state
        from app.bootstrap.system_metrics import TASK_EVENT_LIMIT, cpu_monitor_current, recent_task_starts
        from app.bootstrap.task_loader import discover_task_specs
        specs = discover_task_specs(max_age=TASK_DESCRIPTION_MAX_AGE_SECONDS)
        value = event_snapshot(specs)
        starts = recent_task_starts(business_now()-dt.timedelta(minutes=2), include_active=True)
        active = [item for item in starts if not item.get('end_time')]
        completed = [item for item in starts if item.get('end_time')][-TASK_EVENT_LIMIT:]
        value.update(schema=1, published_at=business_now().isoformat(' '), service=service_state(),
                     task_starts=active+completed, resource_usage=cpu_monitor_current())
        destination = snapshot_path()
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_suffix('.tmp')
        temporary.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')
        os.replace(temporary, destination)
    finally:
        _publish_lock.release()


def start():
    global _started
    from app.settings import WFS_ENABLE_SCHEDULER
    if not WFS_ENABLE_SCHEDULER:
        return
    with _start_lock:
        if _started:
            return
        _started = True
    def loop():
        while True:
            try:
                publish()
            except Exception:
                logger.exception('runtime read model update unavailable')
            time.sleep(2)
    threading.Thread(target=loop, name='wfs-runtime-snapshot', daemon=True).start()
    from app.bootstrap import downtime
    downtime.start(business_now())
