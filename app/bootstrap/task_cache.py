"""The catalog and its invalidation share one lock across readers and registry writers."""
from threading import RLock

catalogs = {}
lock = RLock()


def invalidate_task_cache():
    with lock:
        catalogs.clear()
