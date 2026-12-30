"""Bounded non-blocking pipe reads and a failure excerpt independent of log storage."""
import os

from app.bootstrap.operations import OUTPUT_LIMIT


def _pipe_chunks(pipe, stop):
    """Read raw Popen output without getting stuck on a descendant's open writer."""
    os.set_blocking(pipe.fileno(), False)
    if os.name != 'nt':
        import select
        ready = select.poll()
        ready.register(pipe, select.POLLIN)
    delay = 0.001
    while not stop.is_set():
        part = pipe.read(8192)
        if part is None:  # No data yet. An empty byte string means EOF.
            if os.name == 'nt':
                # Windows select() accepts only sockets. Back off on quiet pipes.
                stop.wait(delay)
                delay = min(0.05, 2 * delay)
            else:
                ready.poll(100)
        elif not part:
            return
        else:
            delay = 0.001
            yield part


def drain_output(pipe, tail, run_id, flags, stop, *, run_path, logger):
    def read_output():
        chunks = _pipe_chunks(pipe, stop) if stop is not None else iter(lambda: pipe.read(8192), b'')
        for part in chunks:
            # The extra byte distinguishes an exact fit from a truncated excerpt.
            tail.extend(part)
            del tail[:max(0, len(tail) - OUTPUT_LIMIT - 1)]
            yield part

    parts = read_output()
    try:
        remaining = max(0, int(os.environ.get('WFS_RUN_LOG_MAX_BYTES', str(5 * 1024 * 1024))))
        with run_path(run_id, 'log').open('wb') as log:
            for part in parts:
                flags['truncated'] |= len(part) > remaining
                if remaining:
                    written = log.write(part[:remaining])
                    log.flush()
                    remaining -= written
    except Exception:
        flags['error'] = True
        logger.exception('live log write unavailable: %s', run_id)
        # Continue collecting the tail even if the file cannot be opened or written.
        try:
            for _ in parts:
                pass
        except (OSError, ValueError):
            pass
    finally:
        pipe.close()
