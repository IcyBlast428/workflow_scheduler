"""Short-lived, read-only analyses. All Web workers forward to the one scheduler
process. Inference uses its own on-demand thread, never a task executor slot.
"""
from dataclasses import dataclass, field
import hashlib
import json
import logging
from threading import Lock, Thread
import time
from uuid import uuid4

from app.bootstrap import ai_archive, ai_evidence, ai_metrics, ai_provider
from app.bootstrap.ai_prompts import messages, PROMPT_VERSION, CODE_REVIEW_VERSION


class BusyError(Exception):
    pass


def analysis_fingerprint(kind, form, evidence, profile, username=None):
    # An admin editing a timeout or another profile does not invalidate a saved answer.
    destination = [profile['id'], profile['model'], profile.get('base_url'), profile.get('disable_thinking')]
    if kind == 'optimization' and profile.get('context_limit'):
        destination.append(profile['context_limit'])
    # Published source trees are immutable. Reading the release + entry from the
    # catalog lets the task page retrieve its report without parsing Python again.
    basis = (evidence[0]['source_version'] if kind in ('description', 'optimization') and evidence
             and evidence[0].get('source_version') else evidence)
    version = CODE_REVIEW_VERSION if kind == 'optimization' else PROMPT_VERSION
    material = [version, kind, form, destination, basis, username if kind == 'docs' else None]
    return hashlib.sha256(json.dumps(material, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


@dataclass
class Analysis:
    kind: str
    form: dict
    evidence: list
    profile_key: tuple
    fingerprint: str
    id: str = field(default_factory=lambda: uuid4().hex)
    readers: set = field(default_factory=set)
    status: str = 'queued'
    answer: str = ''
    review: dict | None = None
    progress: dict | None = None
    message: str = ''
    finished: float = 0
    saved_at: float = 0
    background: bool = False
    queued_at: float = field(default_factory=time.monotonic)
    timing: dict | None = None


def profile_key(profile):
    return profile['id'], profile['model'], profile['revision']


class Analyses:
    def __init__(self):
        self.lock = Lock()
        self.jobs = {}
        self.worker = None

    def _public(self, job):
        data = {'id': job.id, 'status': job.status, 'model': job.profile_key[1]}
        if job.status == 'queued':
            pending = [j.id for j in self.jobs.values() if j.status == 'queued']
            data['position'] = pending.index(job.id) + 1
        elif job.status == 'done':
            data['answer'] = job.answer
            if job.saved_at:
                data['saved_at'] = job.saved_at
        elif job.status == 'failed':
            data['message'] = job.message
        if job.status in ('running', 'failed') and job.answer:
            data['answer'] = job.answer
        if job.status in ('running', 'failed') and job.progress:
            data['progress'] = job.progress
        if job.review is not None:
            data['review'] = job.review
        if job.timing:
            data['timing'] = job.timing
        return data

    def _expire(self):
        cutoff = time.monotonic() - 3600
        for job_id in [j.id for j in self.jobs.values() if j.finished and j.finished < cutoff]:
            del self.jobs[job_id]

    def _existing(self, fingerprint, username):
        self._expire()
        for job in self.jobs.values():
            if job.fingerprint == fingerprint and job.status != 'failed':
                if username is not None:
                    job.readers.add(username)
                return self._public(job)
        return None

    def submit(self, kind, form, evidence, profile, username=None, *, background=False, lookup_only=False):
        fingerprint = analysis_fingerprint(kind, form, evidence, profile, username)
        with self.lock:
            found = self._existing(fingerprint, username)
        if found:
            return found
        saved = ai_archive.load(fingerprint)
        if saved:
            return saved
        with self.lock:
            # Another submitter may have arrived during the archive read.
            found = self._existing(fingerprint, username)
            if found:
                return found
            if lookup_only:
                return {'status': 'missing'}
            pending = [j for j in self.jobs.values() if not j.finished]
            if (background and pending) or len(pending) >= 8 or sum(username in j.readers for j in pending) >= 2:
                raise BusyError('分析队列繁忙，请等已有分析完成后再试。')
            if len(self.jobs) >= 128:
                del self.jobs[next(j.id for j in self.jobs.values() if j.finished)]
            job = Analysis(kind, form, evidence, profile_key(profile), fingerprint,
                           readers={username} if username is not None else set(), background=background)
            self.jobs[job.id] = job
            if self.worker is None:
                self.worker = Thread(target=self._drain, name='wfs-ai-analysis', daemon=True)
                try:
                    self.worker.start()
                except RuntimeError:
                    self.worker = None
                    del self.jobs[job.id]
                    raise BusyError('暂时无法启动分析，请稍后重试。') from None
            return self._public(job)

    def idle(self):
        with self.lock:
            return not any(not j.finished for j in self.jobs.values())

    def internal_result(self, job_id):
        with self.lock:
            job = self.jobs.get(job_id)
            return self._public(job) if job else None

    def get(self, job_id, username):
        with self.lock:
            self._expire()
            job = self.jobs.get(job_id)
            if not job or username not in job.readers:
                return None
            return job.kind, job.form, self._public(job)

    def _drain(self):
        while True:
            with self.lock:
                job = min((j for j in self.jobs.values() if j.status == 'queued'),
                          key=lambda j: j.background, default=None)
                if job is None:
                    self.worker = None
                    return
                job.status = 'running'
            self._run(job)

    @staticmethod
    def _current_profile(job):
        profile = ai_provider.active_profile()
        if not profile or profile_key(profile) != job.profile_key:
            raise ai_provider.ProviderError('模型配置已更改，请重新发起分析。')
        return profile

    def _review_progress(self, job, completed, total, preview=None):
        foreground = None
        with self.lock:
            job.progress = {'completed': completed, 'total': total}
            if preview is not None:
                job.review = preview
            if completed < total and job.background and not job.readers:
                # A directory can take several CPU inference calls. Serve one
                # interactive request between batches using the same model slot.
                foreground = next((j for j in self.jobs.values() if j.status == 'queued' and not j.background), None)
                if foreground:
                    foreground.status = 'running'
        if foreground:
            self._run(foreground)
        if completed < total:
            self._current_profile(job)

    def _run(self, job):
        started = time.monotonic()
        queue_ms = round(1000 * (started - job.queued_at))
        timing = None
        error = ''
        saved_at = 0
        report = None

        def append_text(delta):
            with self.lock:
                job.answer += delta

        try:
            profile = self._current_profile(job)
            if job.kind == 'optimization':
                from app.bootstrap.ai_code_review import review
                evidence = job.evidence
                if 'coverage' not in evidence[0]:
                    evidence = ai_evidence.optimization_sources(job.form, evidence[0]['source_version'])

                def progress(done, total, preview=None):
                    self._review_progress(job, done, total, preview)

                answer, report = review(profile, evidence, progress)
            else:
                answer = ai_provider.complete_stream(profile, messages(job.kind, job.form, job.evidence), append_text)
            created = time.time()
            timing = dict(queue_ms=queue_ms, total_ms=round(1000 * (time.monotonic() - job.queued_at)))
            result = dict(id=job.id, status='done', answer=answer, model=job.profile_key[1], saved_at=created, timing=timing)
            if report is not None:
                result['review'] = report
            try:
                if ai_archive.save(job.fingerprint, result):
                    saved_at = created
            except (OSError, ValueError):
                logging.getLogger(__name__).warning('Could not persist AI analysis %s', job.kind)
        except (ai_provider.ProviderError, ai_evidence.EvidenceError) as exc:
            error = str(exc)
        except Exception as exc:
            logging.getLogger(__name__).warning('AI analysis %s failed (%s)', job.kind, type(exc).__name__)
            error = '分析暂时不可用，请稍后重试。'
        if timing is None:
            timing = dict(queue_ms=queue_ms, total_ms=round(1000 * (time.monotonic() - job.queued_at)))
        ai_metrics.record(job.profile_key, job.kind, not error, timing, (report or {}).get('coverage', {}))
        with self.lock:
            if not error:
                job.answer, job.review = answer, report
            job.message, job.saved_at = error, saved_at
            job.status = 'failed' if error else 'done'
            job.timing = timing
            job.evidence = []
            job.finished = time.monotonic()


analyses = Analyses()
