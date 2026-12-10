"""Verify or register existing releases for named pilot tasks on the original node."""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.bootstrap.cluster_releases import adopt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pid', required=True, action='append', help='Task ID; repeat for each pilot task.')
    parser.add_argument('--apply', action='store_true', help='Upload and register verified releases.')
    args = parser.parse_args()
    failed = False
    for pid in dict.fromkeys(args.pid):
        try:
            print(json.dumps({'pid': pid, 'versions': adopt(pid, args.apply)}, ensure_ascii=False))
        except (KeyError, ValueError, RuntimeError, OSError) as exc:
            print(f'{pid}: {exc}', file=sys.stderr)
            failed = True
    return int(failed)


if __name__ == '__main__':
    sys.exit(main())
