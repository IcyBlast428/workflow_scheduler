"""Create or verify a monthly fingerprint of archived execution history on a stopped platform."""
import argparse
import datetime as dt
import hashlib
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.bootstrap.database import GaussDB
from app.bootstrap.history import RUN_COLUMNS


def fingerprint(db, month):
    if not re.fullmatch(r'[0-9]{4}-(0[1-9]|1[0-2])', month):
        raise ValueError('月份格式应为 YYYY-MM。')
    start = dt.datetime.fromisoformat(month + '-01')
    end = (start + dt.timedelta(days=32)).replace(day=1)
    digest = hashlib.sha256()
    count = 0
    cursor = None
    while True:
        where = 'end_time>=? AND end_time<?'
        params = [start, end]
        if cursor:
            where += ' AND (end_time,id)>(?,?)'
            params.extend(cursor)
        rows = db.execute_query_sql(
            f'SELECT {RUN_COLUMNS} FROM wfs_run_history_archive WHERE {where} ORDER BY end_time,id LIMIT 64',
            params=tuple(params))
        if not rows:
            break
        for row in rows:
            # Stable order and explicit timestamp precision keep equivalent restored rows comparable.
            fields = [v.isoformat(timespec='microseconds') if isinstance(v, dt.datetime) else v for v in row]
            digest.update(json.dumps(fields, ensure_ascii=True, separators=(',', ':')).encode('ascii'))
            digest.update(b'\n')
        count += len(rows)
        cursor = rows[-1][-1], rows[-1][0]
    return dict(format='wfs-archive-month-1', month=month, rows=count, sha256=digest.hexdigest())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--month', required=True, help='Archive month (business time), YYYY-MM')
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--create', type=Path, help='Write a new manifest from the stopped source')
    mode.add_argument('--verify', type=Path, help='Compare the isolated restored database with this manifest')
    args = parser.parse_args()
    with GaussDB() as db:
        actual = fingerprint(db, args.month)
    if args.create:
        with args.create.open('x', encoding='utf-8') as target:
            json.dump(actual, target, indent=2)
    elif actual != json.loads(args.verify.read_text(encoding='utf-8')):
        parser.exit(1, '归档月份、数量或内容摘要与原数据库不一致。\n')
    print(f"{actual['month']} · {actual['rows']} 条归档记录 · SHA-256 {actual['sha256']}")


if __name__ == '__main__':
    main()
