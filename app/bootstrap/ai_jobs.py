"""Short-lived, read-only analyses. All Web workers forward to the one scheduler
process. Inference uses its own on-demand thread, never a task executor slot.
"""
from dataclasses import dataclass, field
import hashlib
import json
import logging
from math import ceil
from threading import Lock, Thread
import time
from uuid import uuid4

from app.bootstrap import ai_archive, ai_evidence, ai_metrics, ai_provider
from app.bootstrap.ai_prompts import messages, PROMPT_VERSION, CODE_REVIEW_VERSION, FAILURE_PROMPT_VERSION


class BusyError(Exception):
    pass


class ModelCooldown(ai_provider.ProviderError):
    def __init__(self, retry_after, *, manual_required=False):
        self.retry_after = retry_after
        message = 'AI 服务暂不可用，请稍后重试。'
        if manual_required:
            message = 'AI 服务尚未恢复，请管理员在模型设置中测试实际生成。'
        super().__init__(message)


QUEUE_WAIT_SECONDS = 120
REVIEW_DEADLINE_SECONDS = 180
OUTAGE_COOLDOWN_SECONDS = 30
MAX_OUTAGE_COOLDOWN_SECONDS = 300


@dataclass
class ModelOutage:
    retry_at: float
    failures: int
    recovery_job: str = ''
    manual_probe_used: bool = False
    manual_required: bool = False

    def retry_after(self, now):
        return max(2 if self.recovery_job else 0, ceil(self.retry_at - now))


def analysis_fingerprint(kind, form, evidence, profile, username=None):
    # An admin editing a timeout or another profile does not invalidate a saved answer.
    destination = [profile['id'], profile['model'], profile.get('base_url'), profile.get('disable_thinking')]
    if kind == 'optimization':
        destination.extend((profile.get('context_limit'), ai_provider.review_output_tokens(profile)))
    # Published source trees are immutable. Reading the release + entry from the
    # catalog lets the task page retrieve its report without parsing Python again.
    basis = (evidence[0]['source_version'] if kind in ('description', 'optimization') and evidence
             and evidence[0].get('source_version') else evidence)
    version = {'optimization': CODE_REVIEW_VERSION, 'failure': FAILURE_PROMPT_VERSION}.get(kind, PROMPT_VERSION)
    material = [version, kind, form, destination, basis, username if kind == 'docs' else None]
    return hashlib.sha256(json.dumps(material, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


@dataclass
class Analysis:
    kind: str
    form: dict
    evidence: list
    profile_key: tuple
    fingerprint: str
    destination: tuple
    inference_budget: int
    id: str = field(default_factory=lambda: uuid4().hex)
    readers: set = field(default_factory=set)
    status: str = 'queued'
    answer: str = ''
    review: dict | None = None
    highlights: list = field(default_factory=list)
    progress: dict | None = None
    message: str = ''
    finished: float = 0
    saved_at: float = 0
    background: bool = False
    queued_at: float = field(default_factory=time.monotonic)
    timing: dict | None = None
    generation: dict | None = None


def profile_key(profile):
    return profile['id'], profile['model'], profile['revision']


def model_destination(profile):
    return profile.get('base_url') or profile['id'], profile['model']


class Analyses:
    def __init__(self, *, clock=None):
        self.lock = Lock()
        self.jobs = {}
        self.outages = {}
        self.worker = None
        self.clock = clock or time.monotonic

    def _public(self, job):
        data = {'id': job.id, 'status': job.status, 'model': job.profile_key[1]}
        if job.status == 'queued':
            pending = sorted((j for j in self.jobs.values() if j.status == 'queued'), key=lambda j: j.background)
            data['position'] = next(index for index, item in enumerate(pending, 1) if item.id == job.id)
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
        if job.highlights:
            data['highlights'] = job.highlights
        if job.generation is not None:
            data['generation'] = job.generation
        if job.timing:
            data['timing'] = job.timing
        return data

    def _expire(self):
        now = self.clock()
        cutoff = now - 3600
        for job in self.jobs.values():
            if job.status == 'queued' and now - job.queued_at >= QUEUE_WAIT_SECONDS:
                self._fail_queued(job, 'AI 排队已超时，请重新提交。', now)
        for job_id in [j.id for j in self.jobs.values() if j.finished and j.finished < cutoff]:
            del self.jobs[job_id]
        for key in [key for key, outage in self.outages.items()
                    if not outage.recovery_job and not outage.manual_required and outage.retry_at < cutoff]:
            del self.outages[key]

    def _fail_queued(self, job, message, now):
        elapsed = round(1000 * (now - job.queued_at))
        job.status, job.message, job.finished = 'failed', message, now
        job.timing, job.evidence = {'queue_ms': elapsed, 'total_ms': elapsed}, []
        outage = self.outages.get(job.destination)
        if outage and outage.recovery_job == job.id:
            outage.recovery_job = ''

    def model_status(self, profile):
        with self.lock:
            self._expire()
            outage = self.outages.get(model_destination(profile))
            delay = outage.retry_after(self.clock()) if outage else 0
            if delay:
                return {'status': 'unavailable', 'retry_after': delay}
            return {'status': 'unavailable'} if outage and outage.manual_required else {'status': 'ready'}

    def recovery_delay(self, profile):
        """None means healthy, zero means the next idle background slot may probe."""
        with self.lock:
            self._expire()
            outage = self.outages.get(model_destination(profile))
            if outage and outage.manual_required:
                return OUTAGE_COOLDOWN_SECONDS
            return outage.retry_after(self.clock()) if outage else None

    def _existing(self, fingerprint, username):
        self._expire()
        for job in self.jobs.values():
            if job.fingerprint == fingerprint and job.status != 'failed':
                if username is not None:
                    job.readers.add(username)
                return self._public(job)
        return None

    def submit(self, kind, form, evidence, profile, username=None, *, background=False, lookup_only=False):
        generation_test = kind == 'generation_test'
        destination = model_destination(profile)
        selected_profile = profile_key(profile)
        fingerprint = uuid4().hex if generation_test else analysis_fingerprint(kind, form, evidence, profile, username)
        with self.lock:
            found = self._existing(fingerprint, username)
        if found:
            return found
        saved = None if generation_test else ai_archive.load(fingerprint)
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
            if generation_test:
                probe = next((j for j in pending if j.kind == kind and j.profile_key == selected_profile), None)
                if probe:
                    if username is not None:
                        probe.readers.add(username)
                    return self._public(probe)
            now = self.clock()
            outage = self.outages.get(destination)
            if outage:
                delay = outage.retry_after(now)
                manual_probe = generation_test and not background and not outage.manual_probe_used
                blocked = outage.manual_required and (not generation_test or background)
                if outage.recovery_job or blocked or (delay and not manual_probe) or (background and not generation_test):
                    raise ModelCooldown(delay, manual_required=outage.manual_required)
            if (background and pending) or len(pending) >= 8 or sum(username in j.readers for j in pending) >= 2:
                raise BusyError('分析队列繁忙，请等已有分析完成后再试。')
            if len(self.jobs) >= 128:
                del self.jobs[next(j.id for j in self.jobs.values() if j.finished)]
            budget = REVIEW_DEADLINE_SECONDS if kind == 'optimization' else profile.get('timeout', 120)
            job = Analysis(kind, form, evidence, selected_profile, fingerprint, destination, budget,
                           readers={username} if username is not None else set(), background=background, queued_at=now)
            self.jobs[job.id] = job
            if self.worker is None:
                self.worker = Thread(target=self._drain, name='wfs-ai-analysis', daemon=True)
                try:
                    self.worker.start()
                except RuntimeError:
                    self.worker = None
                    del self.jobs[job.id]
                    raise BusyError('暂时无法启动分析，请稍后重试。') from None
            if outage:
                outage.recovery_job = job.id
                outage.manual_probe_used = now < outage.retry_at
            return self._public(job)

    def idle(self):
        with self.lock:
            self._expire()
            return not any(not j.finished for j in self.jobs.values())

    def internal_result(self, job_id):
        with self.lock:
            self._expire()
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
                self._expire()
                job = min((j for j in self.jobs.values() if j.status == 'queued'),
                          key=lambda j: j.background, default=None)
                if job is None:
                    self.worker = None
                    return
                job.status = 'running'
            self._run(job)

    @staticmethod
    def _current_profile(job):
        if job.kind == 'generation_test':
            try:
                profile = ai_provider.saved_profile(job.profile_key[0], {'revision': job.profile_key[2]})
            except (ValueError, ai_provider.SettingsConflict):
                raise ai_provider.ProviderError('模型配置已更改，请重新发起测试。') from None
        else:
            profile = ai_provider.active_profile()
        if not profile or profile_key(profile) != job.profile_key:
            raise ai_provider.ProviderError('模型配置已更改，请重新发起分析。')
        return profile

    def _review_progress(self, job, deadline, completed, total, preview=None):
        foreground = None
        with self.lock:
            self._expire()
            job.progress = {'completed': completed, 'total': total}
            if preview is not None:
                job.review = preview
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ai_provider.ReviewDeadline()
            if completed < total and job.background and not job.readers:
                # A directory can take several CPU inference calls. Serve one
                # interactive request between batches using the same model slot.
                candidate = next((j for j in self.jobs.values() if j.status == 'queued' and not j.background), None)
                if candidate and candidate.inference_budget < remaining:
                    foreground = candidate
                    foreground.status = 'running'
        if foreground:
            self._run(foreground)
        if completed < total:
            if time.monotonic() >= deadline:
                raise ai_provider.ReviewDeadline()
            self._verify_destination(job)
            self._current_profile(job)

    def _verify_destination(self, job):
        with self.lock:
            outage = self.outages.get(job.destination)
            if outage and outage.recovery_job != job.id:
                raise ModelCooldown(outage.retry_after(self.clock()), manual_required=outage.manual_required)

    def _update_outage(self, job, temporary_failure, recovered, attempted, now):
        previous = self.outages.get(job.destination)
        if temporary_failure:
            failures = min(5, previous.failures + 1) if previous else 1
            cooldown = min(MAX_OUTAGE_COOLDOWN_SECONDS, OUTAGE_COOLDOWN_SECONDS * 2 ** (failures - 1))
            if not previous and len(self.outages) >= 64:
                del self.outages[min(self.outages, key=lambda key: self.outages[key].retry_at)]
            self.outages[job.destination] = ModelOutage(now + cooldown, failures,
                manual_probe_used=bool(previous and previous.manual_probe_used))
            for pending in self.jobs.values():
                if pending.status == 'queued' and pending.destination == job.destination:
                    self._fail_queued(pending, str(ModelCooldown(cooldown)), now)
        elif recovered:
            self.outages.pop(job.destination, None)
        elif previous and previous.recovery_job == job.id:
            previous.recovery_job = ''
            if attempted:
                # A permanent error or unusable reply must not schedule endless probes.
                previous.manual_required = True

    def _run(self, job):
        started = self.clock()
        queue_ms = round(1000 * (started - job.queued_at))
        timing = None
        error = ''
        saved_at = 0
        report = None
        generation = None
        answer = ''
        failure_parts = []
        highlights = []
        temporary_failure = recovered = attempted = False

        def append_text(delta):
            if job.kind == 'failure':
                # Keep the transport-only selection line out of the displayed text.
                failure_parts.append(delta)
                return
            with self.lock:
                job.answer += delta

        try:
            self._verify_destination(job)
            profile = self._current_profile(job)
            if job.kind == 'generation_test':
                attempted = True
                generation = ai_provider.generation_test(profile)
                recovered = generation['ok']
                if not recovered:
                    error = generation['message'] or '模型生成测试未完成。'
            elif job.kind == 'optimization':
                from app.bootstrap.ai_code_review import review
                deadline = time.monotonic() + REVIEW_DEADLINE_SECONDS
                profile = {**profile, '_review_deadline': deadline}
                evidence = job.evidence
                if 'coverage' not in evidence[0]:
                    evidence = ai_evidence.optimization_sources(job.form, evidence[0]['source_version'])

                def progress(done, total, preview=None):
                    self._review_progress(job, deadline, done, total, preview)

                attempted = True
                answer, report = review(profile, evidence, progress)
                if time.monotonic() >= deadline:
                    raise ai_provider.ReviewDeadline()
                recovered = bool((report.get('budget') or {}).get('batches'))
            else:
                prompt = messages(job.kind, job.form, job.evidence)
                attempted = True
                answer = ai_provider.complete_stream(profile, prompt, append_text)
                if job.kind == 'failure':
                    answer, highlights = ai_evidence.failure_response(answer, job.evidence)
                    if not answer:
                        raise ai_provider.ProviderError('模型未返回诊断正文。')
                recovered = True
            timing = dict(queue_ms=queue_ms, total_ms=round(1000 * (self.clock() - job.queued_at)))
            if job.kind != 'generation_test':
                created = time.time()
                result = dict(id=job.id, status='done', answer=answer, model=job.profile_key[1], saved_at=created, timing=timing)
                if report is not None:
                    result['review'] = report
                if highlights:
                    result['highlights'] = highlights
                try:
                    if ai_archive.save(job.fingerprint, result):
                        saved_at = created
                except (OSError, ValueError):
                    logging.getLogger(__name__).warning('Could not persist AI analysis %s', job.kind)
        except ai_provider.ProviderUnavailable as exc:
            temporary_failure = True
            error = str(exc)
        except (ai_provider.ProviderError, ai_evidence.EvidenceError) as exc:
            error = str(exc)
        except Exception as exc:
            logging.getLogger(__name__).warning('AI analysis %s failed (%s)', job.kind, type(exc).__name__)
            error = '分析暂时不可用，请稍后重试。'
        if timing is None:
            timing = dict(queue_ms=queue_ms, total_ms=round(1000 * (self.clock() - job.queued_at)))
        if error and failure_parts:
            answer, _ = ai_evidence.failure_response(''.join(failure_parts), ())
        if job.kind != 'generation_test':
            ai_metrics.record(job.profile_key, job.kind, not error, timing, (report or {}).get('coverage', {}))
        with self.lock:
            now = self.clock()
            self._update_outage(job, temporary_failure, recovered, attempted, now)
            if not error:
                job.answer, job.review, job.highlights = answer, report, highlights
            elif job.kind == 'failure':
                job.answer = answer
            job.message, job.saved_at = error, saved_at
            job.status = 'failed' if error else 'done'
            job.timing = timing
            job.generation = generation
            job.evidence = []
            job.finished = now


analyses = Analyses()
