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

from app.bootstrap import ai_archive, ai_assistant, ai_evidence, ai_failure, ai_incidents, ai_metrics, ai_provider
from app.bootstrap.ai_prompts import (messages, PROMPT_VERSION, CODE_REVIEW_VERSION, fast_review,
                                      FAILURE_PROMPT_VERSION, failure_settings, failure_direct, failure_system, is_inkling)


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
    if kind == 'failure':
        destination.extend(failure_settings(profile))
    if kind == 'optimization':
        destination.extend((profile.get('context_limit'), ai_provider.review_output_tokens(profile)))
        if fast_review(profile):
            destination.append('inkling-fast.1')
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
    diagnosis: dict | None = None
    reanalyze: bool = False
    comparison_key: str | None = None
    incident: str | None = None
    shared_key: str | None = None
    previous: dict | None = None
    highlights: list = field(default_factory=list)
    progress: dict | None = None
    message: str = ''
    finished: float = 0
    saved_at: float = 0
    background: bool = False
    deferred: bool = False
    queued_at: float = field(default_factory=time.monotonic)
    timing: dict | None = None
    generation: dict | None = None


def profile_key(profile):
    return profile['id'], profile['model'], profile['revision']


def model_destination(profile):
    return profile.get('base_url') or profile['id'], profile['model']


def _diagnosis_profile(profile, form):
    # One manual request only. Never change the shared profile or idle worker.
    if form.get('_deep') and is_inkling(profile):
        return {**profile, 'failure_mode': 'deep'}
    return profile


class Analyses:
    def __init__(self, *, clock=None):
        self.lock = Lock()
        self.jobs = {}
        self.outages = {}
        self.worker = None
        self.clock = clock or time.monotonic

    def _public(self, job):
        data = {'id': job.id, 'status': job.status, 'model': job.profile_key[1]}
        if job.kind == 'chat':
            data.update(chat_id=job.form['chat_id'], sources=job.form['sources'], question=job.form['question'])
            if job.form.get('runtime'):
                data['runs'] = job.form.get('runs', [])
        if job.kind == 'failure' and job.status == 'running':
            data['elapsed_seconds'] = max(0, int(self.clock() - job.queued_at))
        if job.status == 'queued':
            pending = sorted((j for j in self.jobs.values() if j.status == 'queued'), key=lambda j: j.background)
            data['position'] = next(index for index, item in enumerate(pending, 1) if item.id == job.id)
        elif job.status == 'done':
            data['answer'] = job.answer
            if job.saved_at:
                data['saved_at'] = job.saved_at
        elif job.status == 'failed':
            data['message'] = job.message
            if job.deferred:
                data['deferred'] = True
        if job.status in ('running', 'failed') and job.answer:
            data['answer'] = job.answer
        if job.status in ('running', 'failed') and job.progress:
            data['progress'] = job.progress
        if job.review is not None:
            data['review'] = job.review
        if job.diagnosis:
            data['diagnosis'] = job.diagnosis
        if job.previous:
            data['previous'] = job.previous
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

    def _existing(self, fingerprint, username, shared_key=None):
        self._expire()
        for job in reversed(self.jobs.values()):
            if job.fingerprint == fingerprint and job.status != 'failed':
                if username is not None:
                    job.readers.add(username)
                return self._public(job)
            if (shared_key and job.shared_key == shared_key and job.status in ('queued', 'running')
                    and job.fingerprint != fingerprint):
                # The other run's job ID, byte ranges and history must stay private.
                return {'status': 'matching'}
        return None

    def submit(self, kind, form, evidence, profile, username=None, *, background=False, lookup_only=False,
               reanalyze=False):
        result = self._submit(kind, form, evidence, profile, username, background=background,
                              lookup_only=lookup_only, reanalyze=reanalyze)
        if kind == 'failure' and (group := ai_failure.incident_key(evidence)):
            if result.get('status') == 'done' and not result.get('diagnosis', {}).get('reused'):
                ai_failure.count_saved(group, result)
            ai_incidents.flush()
            if stats := ai_incidents.stats(group):
                result = {**result, 'fault_stats': stats}
        return result

    def _submit(self, kind, form, evidence, profile, username, *, background, lookup_only, reanalyze):
        if reanalyze and (kind != 'failure' or lookup_only or background):
            raise ValueError('只有手动故障诊断可以重新分析。')
        if kind == 'failure' and form.get('_deep'):
            if not reanalyze or not is_inkling(profile):
                raise ValueError('深度诊断仅支持手动重新分析 Inkling-2。')
            profile = _diagnosis_profile(profile, form)
        generation_test = kind == 'generation_test'
        destination = model_destination(profile)
        selected_profile = profile_key(profile)
        transient = generation_test or kind in ('knowledge', 'chat')
        fingerprint = uuid4().hex if transient else analysis_fingerprint(kind, form, evidence, profile, username)
        shared_key = ai_failure.reuse_key(evidence, profile, FAILURE_PROMPT_VERSION) if kind == 'failure' else None
        with self.lock:
            found = self._existing(fingerprint, username, None if reanalyze else shared_key)
        if found and not (reanalyze and found['status'] == 'done'):
            return found
        saved = found or (None if transient else ai_archive.load(fingerprint))
        comparison_key = previous = None
        if kind == 'failure':
            comparison_key = ai_failure.comparison_key(form['run_id'], evidence, profile)
            previous = ai_failure.snapshot(ai_archive.load(comparison_key))
            if not previous:
                previous = ai_failure.snapshot(saved)
                # Index pre-upgrade reports the first time their evidence is reauthorized.
                if previous and previous.get('saved_at'):
                    ai_archive.save(comparison_key, previous)
        if not saved and kind == 'failure' and not reanalyze:
            saved = ai_failure.reusable(shared_key)
        if saved and not reanalyze:
            return saved
        with self.lock:
            # Another submitter may have arrived during the archive read.
            found = self._existing(fingerprint, username, None if reanalyze else shared_key)
            if found and not (reanalyze and found['status'] == 'done'):
                return found
            if lookup_only:
                return {'status': 'missing', 'previous': previous} if previous else {'status': 'missing'}
            pending = [j for j in self.jobs.values() if not j.finished]
            if kind in ('knowledge', 'chat'):
                for item in pending:
                    if item.kind != kind:
                        continue
                    if item.form == form:
                        if username:
                            item.readers.add(username)
                        return self._public(item)
                    if kind == 'chat' and item.form['owner'] == username and item.form['chat_id'] == form['chat_id']:
                        raise BusyError('这个对话正在生成回答，请稍候。')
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
            if kind == 'failure' and evidence:
                scope = evidence[0].get('failure_scope', {})
                if scope.get('with_code'):
                    # Only server-side metadata, never accepted as a request field.
                    form = {**form, '_source_pid': scope['pid']}
            job = Analysis(kind, form, evidence, selected_profile, fingerprint, destination, budget,
                           incident=ai_failure.incident_key(evidence) if shared_key else None, shared_key=shared_key,
                           reanalyze=reanalyze, comparison_key=comparison_key, previous=previous,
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

    def assistant_activity(self):
        with self.lock:
            self._expire()
            return {(j.form['pid'], tuple(j.form['scope'][0]['version'])): j.status
                    for j in self.jobs.values() if j.kind == 'knowledge'}

    def active_faults(self):
        with self.lock:
            return {job.shared_key for job in self.jobs.values()
                    if job.shared_key and job.status in ('queued', 'running')}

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
            result = self._public(job)
        if stats := ai_incidents.stats(job.incident):
            result['fault_stats'] = stats
        return job.kind, job.form, result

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
        diagnosis = shared_key = None
        failure_parts = []
        highlights = []
        temporary_failure = recovered = attempted = deferred = False

        pending_marker = ''
        first_text_ms = None

        def append_text(delta):
            nonlocal pending_marker, first_text_ms
            if job.kind == 'failure':
                failure_parts.append(delta)
                # The selection trailer may arrive split at any character boundary.
                marker = '〔重点日志'
                if pending_marker == marker:
                    return
                delta = pending_marker + delta
                pending_marker = ''
                if marker in delta:
                    delta = delta.partition(marker)[0]
                    pending_marker = marker
                elif '〔' in delta and marker.startswith(delta[delta.rindex('〔'):]):
                    delta, _, suffix = delta.rpartition('〔')
                    pending_marker = '〔' + suffix
                if not delta:
                    return
                if first_text_ms is None and delta.strip():
                    first_text_ms = round(1000 * (self.clock() - started))
            with self.lock:
                job.answer += delta

        try:
            self._verify_destination(job)
            profile = self._current_profile(job)
            # A matching run can finish while this one waits for the sole worker.
            shared_key = job.shared_key
            shared = ai_failure.reusable(shared_key) if shared_key and not job.reanalyze else None
            if shared:
                answer, diagnosis = shared['answer'], shared['diagnosis']
            elif ai_provider.host_busy():
                raise ai_provider.InferenceDeferred()
            elif job.kind == 'generation_test':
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
                if job.kind in ('knowledge', 'chat'):
                    job.evidence = ai_assistant.worker_evidence(job.kind, job.form, job.evidence)
                    if is_inkling(profile):
                        profile = {**profile, 'disable_thinking': True}
                if job.kind == 'failure':
                    profile = _diagnosis_profile(profile, job.form)
                    job.evidence, diagnosis = ai_failure.prepare(job.evidence)
                    diagnosis['direct'] = failure_direct(profile)
                    if is_inkling(profile):
                        diagnosis['inkling_mode'] = ('fast' if diagnosis['direct'] else
                                                      'deep' if job.form.get('_deep') else 'inherit')
                    diagnosis['prompt_id'] = hashlib.sha256(failure_system(profile).encode()).hexdigest()[:8]
                    profile = {**profile, 'disable_thinking': diagnosis['direct']}
                    with self.lock:
                        job.diagnosis = diagnosis
                prompt = messages(job.kind, job.form, job.evidence, profile=profile)
                attempted = True
                if job.kind == 'failure':
                    tokens = profile.get('failure_output_tokens', ai_provider.DEFAULT_FAILURE_OUTPUT_TOKENS)
                    answer = ai_provider.complete_stream(profile, prompt, append_text, max_tokens=tokens)
                else:
                    answer = ai_provider.complete_stream(profile, prompt, append_text)
                if job.kind == 'failure':
                    answer, highlights = ai_evidence.failure_response(answer, job.evidence)
                    if not answer:
                        raise ai_provider.ProviderError('模型未返回诊断正文。')
                recovered = True
            timing = dict(queue_ms=queue_ms, total_ms=round(1000 * (self.clock() - job.queued_at)))
            if first_text_ms is not None:
                timing['first_text_ms'] = first_text_ms
            if job.kind in ('knowledge', 'chat'):
                snapshot = dict(answer=answer, saved_at=time.time(), model=profile['model'], timing=timing)
                ai_assistant.persist(job.kind, job.form, job.evidence, snapshot)
                answer, saved_at = snapshot['answer'], snapshot['saved_at']
            elif job.kind != 'generation_test':
                created = shared['saved_at'] if shared else time.time()
                result = dict(id=job.id, status='done', answer=answer, model=job.profile_key[1], saved_at=created, timing=timing)
                if diagnosis:
                    result['diagnosis'] = diagnosis
                if report is not None:
                    result['review'] = report
                if highlights:
                    result['highlights'] = highlights
                try:
                    report_to_save = {**result, 'previous': job.previous} if job.previous and not shared else result
                    if ai_archive.save(job.fingerprint, report_to_save):
                        saved_at = created
                        if job.comparison_key and not shared:
                            ai_archive.save(job.comparison_key, result)
                        if shared_key and not shared:
                            ai_archive.save(shared_key, result)
                except (OSError, ValueError):
                    logging.getLogger(__name__).warning('Could not persist AI analysis %s', job.kind)
        except ai_provider.OutputLimitError as exc:
            error = (f'AI 诊断达到 {exc.max_tokens} tokens 上限，未生成完整报告。可在模型设置中提高「故障诊断输出上限」。'
                     if job.kind == 'failure' else str(exc))
        except ai_provider.InferenceDeferred as exc:
            deferred = True
            attempted = False
            failure_parts.clear()
            error = str(exc)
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
        if job.incident and attempted and not deferred:
            ai_incidents.note(job.incident, job_id=job.id)
            ai_incidents.flush()
        if not deferred and job.kind != 'generation_test' and not (diagnosis and diagnosis['reused']):
            ai_metrics.record(job.profile_key, job.kind, not error, timing, (report or {}).get('coverage', {}))
        with self.lock:
            now = self.clock()
            self._update_outage(job, temporary_failure, recovered, attempted, now)
            if not error:
                job.answer, job.review, job.highlights = answer, report, highlights
                job.diagnosis = diagnosis
            elif job.kind == 'failure':
                job.answer = answer
            job.deferred = deferred
            job.message, job.saved_at = error, saved_at
            job.status = 'failed' if error else 'done'
            job.timing = timing
            job.generation = generation
            job.evidence = []
            job.finished = now


analyses = Analyses()
