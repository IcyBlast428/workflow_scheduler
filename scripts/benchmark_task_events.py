"""Compare legacy and scoped event polls on one Web worker with disposable PostgreSQL."""
import json
import os
from pathlib import Path
import statistics
import sys
import tempfile
import time
from unittest.mock import patch

from werkzeug.security import generate_password_hash

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.test_database import configure


def benchmark():
    from app import create_app
    from app.api.task import views
    from app.bootstrap.database import GaussDB
    from app.bootstrap.runtime_snapshot import snapshot_path
    from app.bootstrap.timebase import business_now

    client = create_app().test_client()
    login = client.post('/api/user/login', json={'username': 'admin', 'password': 'benchmark'})
    if login.json['code'] != 20000:
        raise RuntimeError('Disposable test login failed')
    specs = [dict(pid=f'task_{i:04d}', schedule_enabled=False, schedule_configured=True)
             for i in range(1000)]
    state = views._event_snapshot(specs)
    state.update(schema=1, service={'ready': True},
                 logs={'latest_end_time': '2026-01-01 00:00:00', 'latest_id': 'a' * 32, 'count': 1})
    path = snapshot_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    query = GaussDB.execute_query_sql
    queries = 0

    def counted(*args, **kwargs):
        nonlocal queries
        queries += 1
        return query(*args, **kwargs)

    with (patch.object(views, '_scheduler_control_enabled', return_value=True),
          patch.object(views, '_proxy_scheduler_resource', side_effect=AssertionError('snapshot missed')),
          patch.object(GaussDB, 'execute_query_sql', counted)):
        for tabs in (1, 10):
            for scope in ('', 'tasks', 'logs'):
                queries = total = 0
                durations = []
                for _ in range(12):  # Simulate a new publication before each five-second tick.
                    state['published_at'] = business_now().isoformat()
                    temporary.write_text(json.dumps(state), encoding='utf-8')
                    temporary.replace(path)
                    for _ in range(tabs):
                        start = time.perf_counter()
                        response = client.get('/api/taskinfo/events', query_string={'scope': scope} if scope else {})
                        durations.append((time.perf_counter() - start) * 1000)
                        if response.status_code != 200 or response.json['code'] != 20000:
                            raise RuntimeError('Event read failed')
                        total += len(response.data)
                print(f"{tabs:2} tabs {scope or 'legacy':6}  {total // len(durations):6} B/poll  "
                      f"{total:8} B/min  {queries:4} query calls  median {statistics.median(durations):.2f} ms")


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='wfs-events-bench-') as directory:
        configure(directory)
        os.environ['WFS_ADMIN_PASSWORD_HASH'] = generate_password_hash('benchmark')
        benchmark()
