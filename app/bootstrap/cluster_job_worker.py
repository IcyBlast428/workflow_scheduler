"""Container entry point for a single frozen task. It has no control-plane identity."""
import os
from pathlib import Path
import signal
import subprocess
import sys

from app.bootstrap import artifact_workspace, cluster_bundle


def main():
    digest, entry, memory, cpu, file_mb = sys.argv[1:]
    release = Path('/release')
    if not cluster_bundle.verify_cached(release, digest):
        raise ValueError('节点版本文件校验失败。')
    source = release/'code'
    root = Path('/tmp')
    output = Path(os.environ['WFS_OUTPUT_DIR'])
    run_id = os.environ['WFS_RUN_ID']
    code, script = artifact_workspace.prepare(root, run_id, source, source / entry, output)
    script.resolve().relative_to(code)
    environment = dict(os.environ, WFS_TASK_ROOT=str(code), PYTHONDONTWRITEBYTECODE='1',
                       PYTHONPATH=str(release/'shared-sdk'))
    command = [str(release/'environment/bin/python'), '-u', str(Path(__file__).with_name('worker.py')),
               '--memory-mb', memory, '--cpu-seconds', cpu, '--file-mb', file_mb,
               '--task-root', str(code), str(script)]
    process = subprocess.Popen(command, cwd=code, env=environment, start_new_session=True)
    def stop(*_):
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    signal.signal(signal.SIGTERM, stop)
    try:
        result = process.wait()
    finally:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        artifact_workspace.finish_pending(root, run_id, output)
    return result if result >= 0 else 128 - result


if __name__ == '__main__':
    sys.exit(main())
