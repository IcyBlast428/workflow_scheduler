"""Supervise a launched process independently of database and log setup."""
import logging
import os
from pathlib import Path
import subprocess
import threading
import time

logger = logging.getLogger(__name__)


class Deadline:
    def __init__(self, process, deadline, terminate, cancelled):
        self.expired = threading.Event()
        self._done = threading.Event()

        def expire():
            # A fast task may have finished while its running checkpoint was blocked.
            if self._done.is_set() or cancelled() or process.poll() is not None:
                return
            self.expired.set()
            try:
                terminate(process.pid)
            except Exception:
                logger.exception('Graceful timeout termination failed')
            if not self._done.wait(5) and process.poll() is None:
                try:
                    terminate(process.pid, force=True)
                except Exception:
                    logger.exception('Forced timeout termination failed')

        self._timer = threading.Timer(max(0, deadline - time.monotonic()), expire)
        self._timer.daemon = True
        self._timer.start()

    def close(self):
        self._done.set()
        self._timer.cancel()
        self._timer.join()


def _group_gone(pid):
    try:
        os.killpg(pid, 0)
    except ProcessLookupError:
        return True
    # An orphaned zombie may retain the process group until init reaps it.
    if not Path('/proc/self/stat').exists():
        return False
    for entry in Path('/proc').iterdir():
        if not entry.name.isdigit():
            continue
        try:
            fields = (entry / 'stat').read_text().rsplit(')', 1)[1].split()
        except (FileNotFoundError, ProcessLookupError):
            continue
        if int(fields[2]) == pid and fields[0] not in ('Z', 'X'):
            return False
    return True


def stopped(record):
    """Only inspect a previous PID, never signal one during verification."""
    try:
        pid = record['process_id']
        if os.name == 'nt':
            import ctypes
            kernel = ctypes.WinDLL('kernel32', use_last_error=True)
            kernel.OpenProcess.restype = ctypes.c_void_p
            handle = kernel.OpenProcess(0x100000, False, pid)
            if not handle:
                return ctypes.get_last_error() == 87
            try:
                return kernel.WaitForSingleObject(ctypes.c_void_p(handle), 0) == 0
            finally:
                kernel.CloseHandle(ctypes.c_void_p(handle))
        if not _group_gone(pid):
            return False
        if record.get('systemd_unit'):
            from app.bootstrap.task_isolation import unit_name
            unit = unit_name(record['run_id'])
            if unit != record['systemd_unit']:
                return False
            result = subprocess.run(['systemctl', '--user', 'show', '--property=ActiveState',
                                     '--value', unit], capture_output=True, timeout=3, text=True)
            return result.returncode == 0 and result.stdout.strip() in ('inactive', 'failed')
        return True
    except Exception:
        logger.warning('Cannot confirm process termination', exc_info=True)
        return False
