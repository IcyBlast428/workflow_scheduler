"""Fill versioned analyses one at a time in spare inference slots."""
from collections import deque
from datetime import timedelta
from itertools import chain, islice
import logging
from threading import Lock, Thread
import time

from app.bootstrap import ai_archive, ai_assistant, ai_evidence, ai_failure, ai_incidents, ai_provider, task_description
from app.bootstrap.ai_backlog import FailureBacklog
from app.bootstrap.task_loader import discover_task_specs


_LOG = logging.getLogger(__name__)
_SYSTEM = {'username': 'ai-precompute', 'role': 'admin'}


def recent_failures():
    from app.bootstrap.database import GaussDB
    from app.bootstrap.timebase import business_now

    since = business_now() - timedelta(days=1)
    # Stable keyset pages: don't lose intervening runs while a slow diagnosis is in progress.
    for status in ('failed', 'timed_out', 'interrupted'):
        before = None
        while True:
            query = 'SELECT created_at,pid,run_id FROM wfs_executions WHERE status=? AND created_at>=? '
            params = (status, since)
            if before:
                query += 'AND (created_at<? OR (created_at=? AND run_id<?)) '
                params += (before[0], before[0], before[2])
            with GaussDB() as db:
                rows = db.execute_query_sql(query + 'ORDER BY created_at DESC,run_id DESC LIMIT 256', params=params)
            for _, pid, run_id in rows:
                yield pid, run_id, 'failure'
            if len(rows) < 256:
                break
            before = rows[-1]


class Precompute:
    def __init__(self):
        self.backlog = None
        self.failure_scan_at = 0
        self.scanning = None
        self.indexed = set()
        self.queued_groups = {}
        self.resolved = {}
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

    def _scan_failures(self, now, profile):
        from app.bootstrap.ai_jobs import analyses, analysis_fingerprint
        from app.bootstrap.ai_prompts import FAILURE_PROMPT_VERSION
        if self.backlog is None:
            self.backlog = FailureBacklog()
        if self.scanning is None:
            self.scanning = chain(tuple(self.backlog.entries), recent_failures())
            self.visited = set()
        self.last_diagnosed = {pid: at for pid, at in self.last_diagnosed.items() if now - at < 1800}
        self.resolved = {group: until for group, until in self.resolved.items() if until > time.time()}
        # Count every execution, but persist just one representative per fault, including retries.
        groups = set(self.queued_groups.values())
        active = analyses.active_faults()
        add, discard = [], set()
        batch = list(islice(self.scanning, 64))
        for key in batch:
            self.visited.add(key)
            if key in self.indexed:
                continue
            form = {'run_id': key[1]}
            try:
                rows = ai_evidence.build_evidence('failure', form, _SYSTEM)
            except (ai_evidence.EvidenceError, OSError):
                # Evidence may be unavailable temporarily. Retry discovery on the next pass.
                continue
            self.indexed.add(key)
            group = ai_failure.reuse_key(rows, profile, FAILURE_PROMPT_VERSION)
            saved = ai_archive.load(analysis_fingerprint('failure', form, rows, profile))
            if saved:
                ai_failure.count_saved(ai_failure.incident_key(rows), saved)
                # A report made before fault grouping can seed the shared result too.
                if (group and not saved.get('diagnosis', {}).get('reused') and saved.get('diagnosis')
                        and time.time() - saved.get('saved_at', 0) < ai_failure.REUSE_SECONDS
                        and not ai_failure.reusable(group)):
                    ai_archive.save(group, {k:v for k,v in saved.items() if k != 'previous'})
                discard.add(key)
                continue
            if group:
                if group in self.resolved or group in groups or ai_failure.reusable(group):
                    discard.add(key)
                    continue
                if group in active:
                    # Foreground work already owns this fault. Recheck after it finishes.
                    self.indexed.discard(key)
                    continue
                groups.add(group)
                self.queued_groups[key] = group
            add.append(key)
        if batch:
            ai_incidents.flush()
        due = self.backlog.merge(add, discard=discard)
        self.queued_groups = {k:g for k,g in self.queued_groups.items() if k in self.backlog.entries}
        self.failures = deque(k for k in due if k in self.indexed and
                              (k in self.queued_groups or k[0] not in self.last_diagnosed))
        if len(batch) < 64:
            self.scanning = None
            self.indexed.intersection_update(self.visited)
        self.failure_scan_at = now + (60 if self.scanning is None else 1)

    def _scan(self, now):
        # This catalog contains published tasks and their effective (possibly
        # administrator-selected) entry. Changing just the entry invalidates a report.
        specs = {s['pid']: s for s in sorted(discover_task_specs(max_age=50), key=lambda item: item['pid'])
                 if s.get('task_release') and not s.get('error') and not s.get('main_file_error')}
        keys = [(pid, tuple(ai_assistant.stamp(s)), kind) for pid, s in specs.items()
                for kind in ('description', 'optimization') if kind == 'optimization' or task_description.needs_initial(s)]
        published = {pid:s for pid,s in specs.items() if s.get('managed')}
        try:
            learned = ai_assistant.memories(published)
            keys.extend((pid, tuple(ai_assistant.stamp(s)), 'knowledge')
                        for pid, s in published.items() if pid not in learned)
        except Exception as exc:
            _LOG.warning('Task knowledge scan deferred (%s)', type(exc).__name__)
        live = set(keys)
        self.known = {key: value for key, value in self.known.items() if key in live or key[2] == 'failure'}
        self.retry_at = {key: at for key, at in self.retry_at.items() if key in live and at > now}
        # Keep unfinished work at the head across catalog refreshes. A faulty task
        # must not prevent a different version or another task from being analyzed.
        remaining = dict.fromkeys(key for key in self.candidates if key in live)
        remaining.update(dict.fromkeys(keys))
        # A newly published task's first description precedes routine optimization reports.
        ordered = sorted(remaining, key=lambda key: ('description', 'knowledge', 'optimization').index(key[2]))
        self.candidates = deque(key for key in ordered if key not in self.retry_at and
                                not (key in self.known and ai_archive.present(self.known[key])))
        self.scan_at = now + 60

    def _record_result(self, key, fingerprint, result):
        pid, version, kind = key
        if kind == 'knowledge':
            return  # Stored directly by the worker, independent of the short-lived report cache.
        if kind == 'description':
            # Also used after a restart between archiving an answer and saving it
            # to the task. This write checks the release, entry and editor marker.
            task_description.apply_initial(pid, version[0], version[1], result['answer'])
        if kind == 'failure':
            self.backlog.finish(key)
            group = self.queued_groups.pop(key, None)
            if group:
                self.resolved[group] = (result.get('saved_at') or time.time()) + ai_failure.REUSE_SECONDS
            return
        self.known[key] = fingerprint

    def tick(self):
        from app.bootstrap.ai_jobs import analyses, analysis_fingerprint, BusyError, ModelCooldown
        from app.bootstrap.ai_prompts import PROMPT_VERSION, FAILURE_PROMPT_VERSION, failure_settings, fast_review

        if ai_provider.host_busy():
            return 10
        profile = ai_provider.active_profile()
        if not profile or not profile.get('precompute'):
            return 60
        now = time.monotonic()
        scope = (profile['id'], profile['model'], profile['base_url'], profile['disable_thinking'],
                 profile.get('context_limit'), ai_provider.review_output_tokens(profile), PROMPT_VERSION,
                 FAILURE_PROMPT_VERSION, failure_settings(profile), fast_review(profile))
        if self.scope != scope:
            self.__init__()
            self.scope = scope
        if now >= self.failure_scan_at:
            self._scan_failures(now, profile)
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
                    self.failures = deque(item for item in self.failures if item != key and
                                          (item[0] != key[0] or item in self.queued_groups))
                self.errors = 0
            else:
                if result and result.get('deferred'):
                    delay = 60
                else:
                    self.errors = min(5, self.errors + 1)
                    delay = min(900, 60 * 2 ** (self.errors - 1))
                if key[2] == 'failure':
                    self.backlog.finish(key, delay)
                else:
                    self.retry_at[key] = now + delay
                return delay
        if not analyses.idle():
            return 10
        recovery_delay = analyses.recovery_delay(profile)
        if recovery_delay is not None:
            if recovery_delay:
                return min(recovery_delay, max(1, self.failure_scan_at - now))
            try:
                analyses.submit('generation_test', {}, [], profile, background=True)
            except (BusyError, ModelCooldown):
                pass
            return 5
        if now >= self.scan_at:
            self._scan(now)
        if not self.candidates and not self.failures:
            return max(1, min(60, self.scan_at - now, self.failure_scan_at - now))
        diagnose = bool(self.failures) and (self.prefer_failure or not self.candidates)
        queue = self.failures if diagnose else self.candidates
        self.prefer_failure = not diagnose
        key = queue.popleft()
        pid, version_or_run, kind = key
        form = {'run_id': version_or_run} if diagnose else {'pid': pid}
        try:
            if kind == 'knowledge':
                spec = ai_evidence._task_spec(form)
                if tuple(ai_assistant.stamp(spec)) != version_or_run or ai_assistant.memories({pid:spec}):
                    return 1
                form = ai_assistant.learning_form(spec)
                evidence = []
            elif not diagnose:
                # After a restart, the archive knows the release + entry. Check it
                # before asking the AST analyzer to reread all of this task's sources.
                stamp = [{'source_version': list(version_or_run)}]
                fingerprint = analysis_fingerprint(kind, form, stamp, profile)
                saved = ai_archive.load(fingerprint)
                if saved:
                    self._record_result(key, fingerprint, saved)
                    return 1
            if kind != 'knowledge':
                evidence = stamp if kind == 'optimization' else ai_evidence.build_evidence(kind, form, _SYSTEM)
            if kind in ('description', 'optimization') and evidence[0].get('source_version') != list(version_or_run):
                # The task was republished or its entry changed since the catalog scan.
                self.scan_at = 0
                return 1
            fingerprint = analysis_fingerprint(kind, form, evidence, profile)
            if diagnose:
                saved = ai_archive.load(fingerprint) or ai_failure.reusable(self.queued_groups.get(key))
                if saved:
                    self._record_result(key, fingerprint, saved)
                    return 1
            result = analyses.submit(kind, form, evidence, profile, username=None, background=True)
        except ai_evidence.EvidenceError:
            if diagnose:
                self.backlog.finish(key, 1800)
            else:
                self.retry_at[key] = now + 1800
            return 10
        except (BusyError, ModelCooldown):
            # A foreground request arrived during evidence collection.
            queue.appendleft(key)
            return 10
        if result.get('status') == 'matching':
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
        try:
            _thread.start()
        except RuntimeError:
            _thread = None
            _LOG.warning('AI background analysis could not start')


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
