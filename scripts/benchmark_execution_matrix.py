"""Measure matrix SQL and response sizes on a disposable PostgreSQL schema."""
import datetime as dt
import json
from pathlib import Path
import statistics
import sys
import tempfile
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.test_database import configure


def main():
    with tempfile.TemporaryDirectory(prefix='wfs-matrix-bench-') as folder:
        configure(folder)
        from app.bootstrap import execution_matrix as timeline, recent_execution_matrix as recent
        from app.bootstrap.database import GaussDB
        from app.bootstrap.timebase import business_now
        start = business_now().replace(hour=0, minute=0, second=0, microsecond=0)
        now = start + dt.timedelta(hours=20, minutes=10)
        specs = [dict(pid=f'task-{i}', group_name=f'G{i//15:02}', task_name=f'Task {i:03}') for i in range(150)]
        with GaussDB() as db:
            db.execute_sql("""INSERT INTO wfs_run_history(id,pid,state,start_time,end_time)
                SELECT md5(g::text), 'task-' || (g%150)::text, CASE WHEN g%23=0 THEN 1 ELSE 0 END,
                       CAST(? AS timestamp) + g * interval '0.8 second' - interval '1 second',
                       CAST(? AS timestamp) + g * interval '0.8 second'
                FROM generate_series(0,89999) g""", params=(start, start))
            db.execute_sql('ANALYZE wfs_run_history')
        sql_time = []
        query = GaussDB.execute_query_sql
        def timed(db, *args, **kwargs):
            began = time.perf_counter()
            try:
                return query(db, *args, **kwargs)
            finally:
                sql_time.append((time.perf_counter() - began) * 1000)
        with (patch.object(timeline, 'discover_task_specs', return_value=specs),
              patch.object(recent, 'discover_task_specs', return_value=specs),
              patch.object(timeline, 'business_now', return_value=now),
              patch.object(timeline.scheduler, 'get_job', return_value=None),
              patch.object(GaussDB, 'execute_query_sql', timed)):
            for name, call in [('recent', lambda: recent.snapshot(25)), ('timeline', timeline.snapshot)]:
                sql_ms, total_ms = [], []
                for i in range(6):
                    sql_time.clear()
                    began = time.perf_counter()
                    response = call()
                    if i:  # warm both indexes and any closed time buckets
                        total_ms.append((time.perf_counter()-began)*1000)
                        sql_ms.append(sum(sql_time))
                size = len(json.dumps(response, separators=(',', ':')).encode())
                print(f'{name}: SQL {statistics.median(sql_ms):.1f} ms, '
                      f'snapshot {statistics.median(total_ms):.1f} ms, {size} bytes', flush=True)
                if name == 'recent':
                    assert len(response['tasks']) == 150 and all(len(t['records']) == 25 for t in response['tasks'])
                else:
                    assert response['aggregated'] and response['total_executions'] == 90000
            first = recent.response('25')
            same = recent.response('25', first['cursor'])
            assert same['incremental'] and not same['tasks']
            print('unchanged recent response:', len(json.dumps(same, separators=(',', ':')).encode()), 'bytes')
            with GaussDB() as db:
                db.execute_sql("""INSERT INTO wfs_run_history(id,pid,state,start_time,end_time)
                    VALUES ('bench-late','task-0',1,?,?)""", params=(now,now))
            time.sleep(5.1)  # Next real poll, after the shared snapshot expires.
            delta = recent.response('25', first['cursor'])
            assert delta['incremental'] and [t['pid'] for t in delta['tasks']] == ['task-0']
            print('one changed task:', len(json.dumps(delta, separators=(',', ':')).encode()), 'bytes')


if __name__ == '__main__':
    main()
