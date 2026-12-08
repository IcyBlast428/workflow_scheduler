"""Fill versioned analyses one at a time in spare inference slots."""
from collections import deque
from datetime import timedelta
import logging
from threading import Lock, Thread
import time

from app.bootstrap import ai_archive, ai_evidence, ai_provider, task_description
from app.bootstrap.task_loader import discover_task_specs


_LOG = logging.getLogger(__name__)
_SYSTEM = {'username': 'ai-precompute', 'role': 'admin'}


def recent_failures():
    from app.bootstrap.database import GaussDB
    from app.bootstrap.timebase import business_now

    since = business_now() - timedelta(days=1)
    rows = []
    with GaussDB() as db:
        # Each bounded scan follows the existing (status,created_at) index.
        for status in ('failed', 'timed_out'):
            rows.extend(db.execute_query_sql(
                'SELECT created_at,pid,run_id FROM wfs_executions WHERE status=? AND created_at>=? '
                'ORDER BY created_at DESC LIMIT 50', params=(status, since)))
    latest = {}
    for _, pid, run_id in sorted(rows, reverse=True):
        latest.setdefault(pid, run_id)
        if len(latest) == 20:
            break
    return [(pid, run_id, 'failure') for pid, run_id in latest.items()]


class Precompute:
    def __init__(self):
        self.candidates = deque()
        self.failures = deque()
        self.prefer_failure = True
        self.last_diagnosed = {}
        self.known = {}
        self.retry_at = {}
        self.pending = None
        self.scope = None
        self.scan_at = 0
        self.errors = 0

    def _scan(self, now):
        # This catalog contains published tasks and their effective (possibly
        # administrator-selected) entry. Changing just the entry invalidates a report.
        keys = [(s['pid'], (s['task_release'], s['main_file']), kind)
                for s in sorted(discover_task_specs(max_age=50), key=lambda item: item['pid'])
                if s.get('task_release') and not s.get('error') and not s.get('main_file_error')
                for kind in ('description', 'optimization')
                if kind == 'optimization' or task_description.needs_initial(s)]
        failures = recent_failures()
        live = set(keys + failures)
        self.known = {key: value for key, value in self.known.items() if key in live}
        self.retry_at = {key: at for key, at in self.retry_at.items() if key in live and at > now}
        # Keep unfinished work at the head across catalog refreshes. A faulty task
        # must not prevent a different version or another task from being analyzed.
        remaining = dict.fromkeys(key for key in self.candidates if key in live)
        remaining.update(dict.fromkeys(keys))
        # A newly published task's first description precedes routine optimization reports.
        ordered = sorted(remaining, key=lambda key: key[2] != 'description')
        self.candidates = deque(key for key in ordered if key not in self.retry_at and
                                not (key in self.known and ai_archive.present(self.known[key])))
        self.last_diagnosed = {pid: at for pid, at in self.last_diagnosed.items() if now - at < 1800}
        # One continuously failing minute job should not consume every idle inference slot.
        self.failures = deque(key for key in failures if key[0] not in self.last_diagnosed
                              and key not in self.retry_at
                              and not (key in self.known and ai_archive.present(self.known[key])))
        self.scan_at = now + 60

    def _record_result(self, key, fingerprint, result):
        pid, version, kind = key
        if kind == 'description':
            # Also used after a restart between archiving an answer and saving it
            # to the task. This write checks the release, entry and editor marker.
            task_description.apply_initial(pid, version[0], version[1], result['answer'])
        self.known[key] = fingerprint

    def tick(self):
        from app.bootstrap.ai_jobs import analyses, analysis_fingerprint, BusyError, ModelCooldown
        from app.bootstrap.ai_prompts import PROMPT_VERSION

        profile = ai_provider.active_profile()
        if not profile or not profile.get('precompute'):
            return 60
        now = time.monotonic()
        scope = (profile['id'], profile['model'], profile['base_url'], profile['disable_thinking'],
                 profile.get('context_limit'), ai_provider.review_output_tokens(profile), PROMPT_VERSION)
        if self.scope != scope:
            self.__init__()
            self.scope = scope
        if self.pending:
            job_id, key, fingerprint = self.pending
            result = analyses.internal_result(job_id)
            state = result.get('status') if result else None
            if state in ('queued', 'running'):
                return 8
            self.pending = None
            if state == 'done':
                self._record_result(key, fingerprint, result)
                if key[2] == 'failure':
                    self.last_diagnosed[key[0]] = now
                self.errors = 0
            else:
                self.errors = min(5, self.errors + 1)
                delay = min(900, 60 * 2 ** (self.errors - 1))
                self.retry_at[key] = now + delay
                return delay
        if not analyses.idle():
            return 10
        recovery_delay = analyses.recovery_delay(profile)
        if recovery_delay is not None:
            if recovery_delay:
                return recovery_delay
            try:
                analyses.submit('generation_test', {}, [], profile, background=True)
            except (BusyError, ModelCooldown):
                pass
            return 5
        if now >= self.scan_at:
            self._scan(now)
        if not self.candidates and not self.failures:
            return min(60, max(1, self.scan_at - now))
        diagnose = bool(self.failures) and (self.prefer_failure or not self.candidates)
        queue = self.failures if diagnose else self.candidates
        self.prefer_failure = not diagnose
        key = queue.popleft()
        pid, version_or_run, kind = key
        form = {'run_id': version_or_run} if diagnose else {'pid': pid}
        try:
            if not diagnose:
                # After a restart, the archive knows the release + entry. Check it
                # before asking the AST analyzer to reread all of this task's sources.
                stamp = [{'source_version': list(version_or_run)}]
                fingerprint = analysis_fingerprint(kind, form, stamp, profile)
                saved = ai_archive.load(fingerprint)
                if saved:
                    self._record_result(key, fingerprint, saved)
                    return 1
            evidence = stamp if kind == 'optimization' else ai_evidence.build_evidence(kind, form, _SYSTEM)
            if not diagnose and evidence[0].get('source_version') != list(version_or_run):
                # The task was republished or its entry changed since the catalog scan.
                self.scan_at = 0
                return 1
            fingerprint = analysis_fingerprint(kind, form, evidence, profile)
            if diagnose and ai_archive.load(fingerprint):
                self.known[key] = fingerprint
                return 1
            result = analyses.submit(kind, form, evidence, profile, username=None, background=True)
        except ai_evidence.EvidenceError:
            self.retry_at[key] = now + 1800
            return 10
        except (BusyError, ModelCooldown):
            # A foreground request arrived during evidence collection.
            queue.appendleft(key)
            return 10
        if result.get('status') == 'done':
            # A foreground run may have populated the archive while collecting
            # evidence. Its job ID need not exist in this process's memory.
            self._record_result(key, fingerprint, result)
            return 1
        self.pending = (result['id'], key, fingerprint)
        return 8


_lock = Lock()
_thread = None


def start():
    """Called only by ext_init in the singleton scheduling process, after startup."""
    global _thread
    with _lock:
        if _thread and _thread.is_alive():
            return
        _thread = Thread(target=_loop, name='wfs-ai-precompute', daemon=True)
        _thread.start()


def _loop():
    worker = Precompute()
    delay = 20
    cleanup_at = 0
    while True:
        time.sleep(delay)
        now = time.monotonic()
        if now >= cleanup_at:
            cleanup_at = now + 86400
            try:
                ai_archive.maintain()
            except OSError as exc:
                _LOG.warning('AI archive cleanup deferred (%s)', type(exc).__name__)
        try:
            delay = worker.tick()
        except Exception as exc:
            # Platform DB and model availability must never stop the scheduler.
            _LOG.warning('AI background scan deferred (%s)', type(exc).__name__)
            delay = 60
