"""Preview one historical execution's local outputs and optionally start replication."""
import argparse
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def adopt(run_id, apply=False):
    from app.bootstrap import cluster_artifacts as replicas
    from app.bootstrap import task_artifacts
    from app.bootstrap.operations import TERMINAL, read_run
    from app.bootstrap.task_source import SourceError

    node = os.environ.get('WFS_ARTIFACT_NODE', '')
    if not replicas.NODE.fullmatch(node):
        raise ValueError('请在原节点设置 WFS_ARTIFACT_NODE 后运行。')
    record = read_run(run_id)
    if record.get('run_id') != run_id or record.get('status') not in TERMINAL:
        raise ValueError('仅可导入身份匹配且已结束的执行。')
    if record.get('output_layout') != 'per-run-v1':
        raise ValueError('此执行没有独立输出目录记录，无法从共享目录推断文件归属。')
    if any(record.get(key) and record[key] != node for key in ('execution_node', 'artifact_node')):
        raise ValueError('执行记录的来源与当前节点不符。')
    pid, trial = record['pid'], record.get('source') == 'trial'
    _, relative, output = task_artifacts.output_directory(pid, run_id, trial=trial)
    if not output.is_dir():
        raise ValueError('本节点缺少该次执行的原始输出目录。')
    identity = dict(run_id=run_id, pid=pid, trial=trial, origin=node)
    item = replicas.record(run_id)
    if item and any(item.get(key) != value for key, value in identity.items()):
        raise ValueError('已有产物登记与当前执行或节点不符。')
    summary = dict(identity, directory=relative.as_posix())
    if item and item['files'] is not None:
        return dict(summary, status='already_sealed', files=item['files'], replicas=item['replicas'])
    files = {}
    for name in replicas.regular_files(output):
        if len(files) >= replicas.MAX_FILES:
            raise ValueError('单次执行超过产物数量上限。')
        with replicas._safe_file(output, name) as stream:
            files[name] = {'size': os.fstat(stream.fileno()).st_size}
    if not apply:
        return dict(summary, status='preview', files=files)
    replica = replicas.Replica.configured()
    replicas.declare(run_id, pid, trial, node)
    replica.reconcile(replicas.record(run_id))
    result = replicas.record(run_id)
    if result['files'] is None:
        raise SourceError('尚未完成封存，请检查节点服务后重试。', 503)
    return dict(summary, status='sealed', files=result['files'], replicas=result['replicas'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run_id', help='历史执行编号')
    parser.add_argument('--apply', action='store_true', help='验证原始目录后封存并开始节点复制')
    args = parser.parse_args()
    try:
        result = adopt(args.run_id, args.apply)
    except (ValueError, OSError, KeyError) as exc:
        parser.exit(1, f'{exc}\n')
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
