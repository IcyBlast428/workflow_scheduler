"""Recover execution checkpoints without admitting work or scheduling new jobs."""
import logging
import os
from pathlib import Path
import signal
import time

from app.bootstrap import journal
from app.bootstrap.running_state import runnings

logger = logging.getLogger(__name__)


def recover_active(directory, indexed_ids, *, read_run, recover_record):
    """Startup only. The caller holds the exclusive scheduler lease.

    Validate the complete local index before interrupting any run. A record can
    exist in both indexes, or only in a recovery file after a database outage.
    """
    for record in journal.cleanup_pending(directory):
        if record.get('cleanup_pending'):
            runnings.block_cleanup(record['pid'], record['run_id'])

    run_ids = dict.fromkeys(indexed_ids)
    active = journal.active(directory, spool_limit=None, strict=True)
    run_ids.update(dict.fromkeys(record['run_id'] for record in active))
    for run_id in run_ids:
        with journal.run_lock(run_id):
            # A terminal journal checkpoint takes precedence over a stale SQL status.
            recover_record(read_run(run_id))


def stop_orphan(record):
    """Only clean up a process whose ownership can be confirmed after a restart."""
    if record.get('systemd_unit'):
        from app.bootstrap.task_isolation import stop, unit_name
        if record['systemd_unit'] == unit_name(record['run_id']):
            stop(record['systemd_unit'])
    process_id = record.get('process_id')
    if not process_id or os.name == 'nt':
        return
    proc = Path(f'/proc/{process_id}')
    try:
        if not proc.exists():
            return
        identity = proc.joinpath('stat').read_text().split()[21]
        if record.get('process_identity') == identity and b'worker.py' in proc.joinpath('cmdline').read_bytes():
            os.killpg(process_id, signal.SIGKILL)
    except OSError:
        logger.warning('orphan process cleanup unavailable: %s', process_id)


def replay_pending(directory, batch, deadline, *, run_path, repair):
    """Bounded periodic recovery. Never interrupt a live run or re-execute a task."""
    processed = 0
    for candidate in journal.pending(directory, batch, include_spooled=False):
        if time.monotonic() >= deadline:
            break
        run_id = candidate['run_id']
        try:
            with journal.run_lock(run_id):
                # Files already had their own pass. Do not replace a newer checkpoint
                # with a stale index row, or retry the same file in this pass.
                if run_path(run_id).exists():
                    journal.defer(directory, run_id, seconds=300)
                    continue
                if not repair(run_id):
                    journal.defer(directory, run_id)
                    continue
            processed += 1
        except Exception:
            journal.defer(directory, run_id)
            logger.exception('journal maintenance failed: %s', run_id)
    return processed
