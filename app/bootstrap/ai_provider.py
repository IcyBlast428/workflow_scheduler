"""Optional model profiles and the bounded inference transport.

The administrator's connection probe runs on the Web service. Inference
runs in a separate worker and never occupies a scheduled task executor.
"""
import http.client
import json
import os
import re
import socket
import threading
import time
from urllib.parse import urlsplit

from app.bootstrap.ai_prompts import FAILURE_TEMPLATE, is_inkling
from app.bootstrap.auxiliary_store import gauss_store
from app.bootstrap.connection_settings import _cipher


class ProviderError(RuntimeError):
    """Safe to display; never include remote error bodies, prompts or keys."""


class InferenceDeferred(ProviderError):
    """Local work has priority. This is not a model outage."""

    def __init__(self):
        super().__init__("任务正在执行或主机负载较高，AI 已让出资源，请稍后查看。")


def host_busy(*, starting=True):
    from app.bootstrap.dispatch_control import spare_capacity
    from app.bootstrap.global_vars import runnings
    if runnings.count():
        return True
    spare = spare_capacity(starting=starting)
    if spare is not None:
        return not spare
    if not starting:
        return False
    try:
        cpus = getattr(os, "process_cpu_count", os.cpu_count)() or 1
        return os.getloadavg()[0] >= cpus * 0.8
    except (AttributeError, OSError):
        return False


class ProviderUnavailable(ProviderError):
    """A connection, response timeout or temporary HTTP failure."""


class ReviewDeadline(ProviderError):
    def __init__(self):
        super().__init__("代码审阅超过总时限，请缩小审阅范围后重试。")


class OutputLimitError(ProviderError):
    def __init__(self, max_tokens):
        self.max_tokens = max_tokens
        super().__init__(f"模型回答达到输出上限（{max_tokens} tokens），请缩小分析范围后重试。")


class SettingsConflict(ValueError):
    pass


OUTPUT_TOKENS = 600
DEFAULT_REVIEW_OUTPUT_TOKENS = 1600
DEFAULT_FAILURE_OUTPUT_TOKENS = 2048
MIN_REVIEW_OUTPUT_TOKENS = 256
MAX_REVIEW_OUTPUT_TOKENS = 8192


def review_output_tokens(profile):
    return profile.get("review_output_tokens", DEFAULT_REVIEW_OUTPUT_TOKENS)


def defaults():
    return {"revision": 0, "enabled": False, "precompute": False, "active_id": "local-qwen",
            "profiles": [{"id": "local-qwen", "name": "本机 Qwen 35B-A3B",
                          "base_url": "http://127.0.0.1:8080/v1", "model": "qwen3.6-35b-a3b",
                          "api_key": "", "timeout": 120, "disable_thinking": True,
                          "failure_prompt": "", "failure_mode": "auto",
                          "failure_output_tokens": DEFAULT_FAILURE_OUTPUT_TOKENS,
                          "review_output_tokens": DEFAULT_REVIEW_OUTPUT_TOKENS}]}


def _read(db):
    row = db.execute("SELECT revision,payload FROM settings WHERE name=?", ("ai-models",)).fetchone()
    if not row:
        return defaults()
    from cryptography.fernet import InvalidToken
    try:
        settings = {"precompute": False, **json.loads(_cipher("ai-models").decrypt(row[1])), "revision": row[0]}
        for profile in settings["profiles"]:
            profile.setdefault("review_output_tokens", DEFAULT_REVIEW_OUTPUT_TOKENS)
            profile.setdefault("failure_output_tokens", DEFAULT_FAILURE_OUTPUT_TOKENS)
            profile.setdefault("failure_prompt", "")
            profile.setdefault("failure_mode", "auto")
        return settings
    except (InvalidToken, ValueError, TypeError):
        raise ProviderError("无法读取模型配置，请管理员核对平台加密密钥。") from None


def saved():
    with gauss_store("publishing") as db:
        return _read(db)


def public(settings):
    profiles = [{**{k: v for k, v in p.items() if k != "api_key"}, "api_key_set": bool(p["api_key"]),
                 "review_output_tokens": review_output_tokens(p)}
                for p in settings["profiles"]]
    return {**settings, "profiles": profiles, "failure_template": dict(FAILURE_TEMPLATE)}


def _field(value, label, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit or not value.isprintable():
        raise ValueError(f"请填写有效的{label}。")
    return value.strip()


def _base_url(value):
    value = _field(value, "模型地址", 1024).rstrip("/")
    try:
        url = urlsplit(value)
        if (url.scheme not in ("http", "https") or not url.hostname or url.username is not None
                or url.password is not None or not value.isascii() or any(c in value for c in "\\?#")
                or any(c.isspace() for c in value) or url.port == 0):
            raise ValueError
    except ValueError:
        raise ValueError("模型地址应为 HTTP/HTTPS API 根地址，不包含账号、密钥或查询参数。") from None
    return value if url.path else value + "/v1"


def validate_profile(profile, previous):
    if not isinstance(profile, dict):
        raise ValueError("模型配置必须为对象。")
    identifier = profile.get("id")
    if not isinstance(identifier, str) or not re.fullmatch("[A-Za-z0-9_-]{1,64}", identifier):
        raise ValueError("模型配置标识无效。")
    base_url = _base_url(profile.get("base_url"))
    timeout = profile.get("timeout", 120)
    if type(timeout) != int or not 5 <= timeout <= 600:
        raise ValueError("推理超时应为 5 至 600 秒。")
    window = profile.get("context_limit", previous.get("context_limit"))
    if window is not None and (type(window) is not int or not 1024 <= window <= 4_194_304):
        raise ValueError("上下文上限应为 1024 至 4194304 tokens，或留空自动检测。")
    output_tokens = profile.get("review_output_tokens", review_output_tokens(previous))
    if type(output_tokens) is not int or not MIN_REVIEW_OUTPUT_TOKENS <= output_tokens <= MAX_REVIEW_OUTPUT_TOKENS:
        raise ValueError(f"代码审阅输出上限应为 {MIN_REVIEW_OUTPUT_TOKENS} 至 {MAX_REVIEW_OUTPUT_TOKENS} tokens。")
    failure_tokens = profile.get("failure_output_tokens", previous.get("failure_output_tokens", DEFAULT_FAILURE_OUTPUT_TOKENS))
    if type(failure_tokens) != int or not 256 <= failure_tokens <= 8192:
        raise ValueError("故障诊断输出上限应为 256 至 8192 tokens。")
    mode = profile.get("failure_mode", previous.get("failure_mode", "auto"))
    if mode not in ("auto", "inherit", "direct"):
        raise ValueError("请选择有效的诊断模式。")
    prompt = profile.get("failure_prompt", previous.get("failure_prompt", ""))
    limit = FAILURE_TEMPLATE["limit"]
    if (not isinstance(prompt, str) or len(prompt) > limit or
            any(not c.isprintable() and c not in "\n\r\t\u3000" for c in prompt)):
        raise ValueError(f"故障诊断提示词最多 {limit} 字，不能包含特殊控制字符。")
    prompt = prompt.replace("\r\n", "\n").replace("\r", "\n").strip()
    if prompt == FAILURE_TEMPLATE["default"]:
        prompt = ""
    disable_thinking = profile.get("disable_thinking", False)
    fast_review = profile.get("inkling_fast_review", previous.get("inkling_fast_review", True))
    clear_key = profile.get("clear_key", False)
    if type(disable_thinking) != bool or type(clear_key) != bool or type(fast_review) != bool:
        raise ValueError("模型配置开关无效。")
    key = profile.get("api_key", "")
    if not isinstance(key, str) or len(key) > 4096 or not re.fullmatch(r"[!-~]*", key):
        raise ValueError("API 密钥仅允许可见 ASCII 字符。")
    if clear_key and key:
        raise ValueError("清除密钥时请勿同时填写新密钥。")
    if not key and not clear_key and previous.get("api_key"):
        if base_url != previous["base_url"]:
            raise ValueError("更换地址时请重新填写密钥，或勾选清除原密钥。")
        key = previous["api_key"]
    return {"id": identifier, "name": _field(profile.get("name"), "显示名称", 80),
            "base_url": base_url, "model": _field(profile.get("model"), "模型 ID", 180),
            "api_key": key, "timeout": timeout, "disable_thinking": disable_thinking,
            "inkling_fast_review": fast_review,
            "failure_prompt": prompt, "failure_mode": mode,
            "context_limit": window, "review_output_tokens": output_tokens, "failure_output_tokens": failure_tokens}


def check_revision(form, settings):
    if not isinstance(form, dict) or type(form.get("revision")) != int:
        raise ValueError("缺少有效的配置版本。")
    if form["revision"] != settings["revision"]:
        raise SettingsConflict("配置已被其他管理员更新，请重新加载后再试。")


def save(form):
    with gauss_store("publishing") as db:
        db.execute("BEGIN")
        current = _read(db)
        check_revision(form, current)
        existing = {p["id"]: p for p in current["profiles"]}
        items = form.get("profiles")
        if not isinstance(items, list) or len(items) > 16:
            raise ValueError("最多可保存 16 个模型。")
        profiles = []
        for item in items:
            previous = existing.get(str(item.get("id")), {}) if isinstance(item, dict) else {}
            profiles.append(validate_profile(item, previous))
        ids = {p["id"] for p in profiles}
        if len(ids) != len(profiles):
            raise ValueError("模型配置标识重复。")
        enabled, active = form.get("enabled"), form.get("active_id")
        if type(enabled) != bool or not isinstance(active, str) or (active not in ids and (enabled or active)):
            raise ValueError("请选择有效的当前模型。")
        precompute = form.get("precompute", current.get("precompute", False))
        if type(precompute) is not bool:
            raise ValueError("后台分析开关无效。")
        settings = {"enabled": enabled, "precompute": precompute, "active_id": active, "profiles": profiles}
        payload = _cipher("ai-models").encrypt(json.dumps(settings, ensure_ascii=False).encode())
        revision = current["revision"] + 1
        db.replace("settings", ("name", "revision", "payload"), ("ai-models", revision, payload))
    return public({**settings, "revision": revision})


def active_profile(*, allow_disabled=False):
    value = saved()
    if value["enabled"] or allow_disabled:
        for profile in value["profiles"]:
            if profile["id"] == value["active_id"]:
                return {**profile, "revision": value["revision"],
                        "precompute": value["enabled"] and value.get("precompute", False)}
    return None


def _chunks(response, limit):
    total = 0
    while chunk := response.read1(16384):
        total += len(chunk)
        if total > limit:
            raise ProviderError("模型响应超过大小限制。")
        yield chunk


class _StreamingUnsupported(Exception):
    """The endpoint explicitly rejected the stream parameter before inference."""


def _request(profile, resource, payload=None, *, on_text=None, deadline=None):
    # Direct connections do not consult environment proxies, reuse API keys on
    # redirects, or inherit .netrc credentials.
    url = urlsplit(profile["base_url"])
    transport = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
    timeout = min(profile["timeout"], 5) if payload is None else profile["timeout"]
    headers = {"Accept": "text/event-stream, application/json" if on_text is not None else "application/json"}
    body = None
    if payload is not None:
        body = json.dumps(payload, ensure_ascii=False).encode()
        headers["Content-Type"] = "application/json"
    if profile["api_key"]:
        headers["Authorization"] = "Bearer " + profile["api_key"]
    deadline = deadline if deadline is not None else time.monotonic() + timeout
    review_deadline = profile.get('_review_deadline')
    if review_deadline is not None:
        deadline = min(deadline, review_deadline)

    def timeout_error():
        if review_deadline is not None and time.monotonic() >= review_deadline:
            return ReviewDeadline()
        return ProviderUnavailable("模型服务响应超时，请稍后重试。")

    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise timeout_error()
    connection = transport(url.hostname, url.port, timeout=min(5, remaining))
    stopped = threading.Event()
    yielded = threading.Event()
    try:
        if body and host_busy():
            raise InferenceDeferred()
        connection.connect()
        sock = connection.sock
        def expire():
            # A per-read timeout alone does not bound a constantly trickling stream.
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        remaining = max(.001, deadline - time.monotonic())
        sock.settimeout(remaining)

        def watch():
            # The external model can be silent for the whole prompt evaluation.
            # Disconnect even then, without adding callbacks to task dispatch.
            remaining_time = remaining
            while not stopped.wait(min(0.5, remaining_time) if body else remaining_time):
                if time.monotonic() >= deadline:
                    expire()
                    return
                if body and host_busy(starting=False):
                    yielded.set()
                    expire()
                    return
                remaining_time = max(0, deadline - time.monotonic())

        threading.Thread(target=watch, name='wfs-ai-watch', daemon=True).start()
        connection.request("POST" if body else "GET", url.path.rstrip("/") + resource, body=body, headers=headers)
        with connection.getresponse() as response:
            if response.status != 200:
                if on_text is not None and response.status in (400, 422):
                    info = b"".join(_chunks(response, 16 * 1024)).lower()
                    if b'stream' in info and re.search(rb'not supported|unsupported|not permitted|not implemented|extra_forbidden|must be false', info):
                        raise _StreamingUnsupported()
                error = ProviderUnavailable if response.status in (408, 429, 500, 502, 503, 504) else ProviderError
                raise error(f"模型服务返回 HTTP {response.status}，请核对服务状态、模型 ID 和凭据。")
            media = response.getheader("Content-Type", "").split(";", 1)[0].strip().lower()
            max_tokens = (payload or {}).get("max_tokens", OUTPUT_TOKENS)
            if on_text is not None and media == "text/event-stream":
                stream_bytes = max(1024 * 1024, max_tokens * 1024)
                result = _stream_answer(_chunks(response, stream_bytes), on_text, max_tokens)
            else:
                result = json.loads(b"".join(_chunks(response, 256 * 1024)))
                if on_text is not None:
                    result = _json_answer(result, on_text, max_tokens)
            if time.monotonic() > deadline:
                raise TimeoutError
            return result
    except TimeoutError:
        raise timeout_error() from None
    except ProviderUnavailable:
        if time.monotonic() >= deadline:
            raise timeout_error() from None
        raise
    except (OSError, http.client.HTTPException):
        if time.monotonic() >= deadline:
            raise timeout_error() from None
        raise ProviderUnavailable("无法连接模型服务，请确认模型已启动且地址可达。") from None
    except (ValueError, RecursionError):
        raise ProviderError("模型服务未返回有效的 JSON 响应。") from None
    finally:
        stopped.set()
        connection.close()
        if yielded.is_set():
            raise InferenceDeferred() from None


def _token_limit(value):
    # Only expose whole counts that the browser can represent exactly.
    return value if type(value) is int and 0 < value < 2**53 else None


def _context_window(profile, model, deadline):
    # Model-list metadata is scoped to the selected model, even on shared gateways.
    is_llama = model.get("owned_by") == "llamacpp"
    meta = model.get("meta")
    if is_llama and isinstance(meta, dict) and (limit := _token_limit(meta.get("n_ctx"))):
        return limit  # llama.cpp reports the per-slot capacity here, separate from n_ctx_train.
    for key in ("max_model_len", "context_length"):
        if limit := _token_limit(model.get(key)):
            return limit
    if not is_llama:
        return None

    # Older llama.cpp builds expose the active slot window only at /props.
    # Preserve the reverse proxy's deployment prefix and never follow redirects.
    server = {**profile, "base_url": profile["base_url"].removesuffix("/v1")}
    try:
        props = _request(server, "/props", deadline=deadline)
    except ProviderError:
        return None
    if not isinstance(props, dict) or props.get("model_alias") != model.get("id"):
        return None
    settings = props.get("default_generation_settings")
    return _token_limit(settings.get("n_ctx")) if isinstance(settings, dict) else None


def _probe_profile(profile):
    deadline = time.monotonic() + min(profile["timeout"], 5)
    data = _request(profile, "/models", deadline=deadline)
    models = data.get("data") if isinstance(data, dict) else None
    if isinstance(models, list):
        for model in models:
            if isinstance(model, dict) and model.get("id") == profile["model"]:
                return {"model": profile["model"], "context_window": _context_window(profile, model, deadline)}
    raise ProviderError("服务已连接，但模型列表里没有这个 ID，请核对启动时的模型别名。")


def model_reachable(profile):
    """Check connectivity without starting an inference or requiring a model list."""
    try:
        _request(profile, "/models", deadline=time.monotonic() + min(profile["timeout"], 2))
    except ProviderUnavailable:
        return False
    except ProviderError:
        # Some compatible gateways only implement chat completions.
        pass
    return True


def saved_profile(identifier, version=None):
    current = saved()
    if version is not None:
        check_revision(version, current)
    for profile in current["profiles"]:
        if profile["id"] == identifier:
            return {**profile, "revision": current["revision"]}
    raise ValueError("请选择已保存的模型配置。")


def saved_context(identifier, version=None):
    return _probe_profile(saved_profile(identifier, version))


def review_window(profile):
    """Probe once per fresh directory review; chat-only gateways can use an administrator's limit."""
    try:
        detected = _probe_profile(profile)["context_window"]
    except (ProviderUnavailable, ReviewDeadline):
        raise
    except ProviderError:
        detected = None
    configured = profile.get("context_limit")
    if detected and (not configured or detected <= configured):
        return detected, "reported"
    return (configured, "configured") if configured else (4096, "fallback")


def probe(form):
    current = saved()
    check_revision(form, current)
    candidate = form.get("profile")
    identifier = candidate.get("id") if isinstance(candidate, dict) else None
    previous = next((p for p in current["profiles"] if p["id"] == identifier), {})
    return _probe_profile(validate_profile(candidate, previous))


def inkling_review_token(profile):
    """Resolve the optional llama.cpp thinking marker once per review, never from task data."""
    server = {**profile, "base_url": profile["base_url"].removesuffix("/v1")}
    try:
        data = _request(server, "/tokenize", {"content": "<|content_thinking|>", "parse_special": True,
                                              "add_special": False}, deadline=time.monotonic() + 2)
    except (InferenceDeferred, ReviewDeadline, ProviderUnavailable):
        raise
    except ProviderError:
        # A chat-only gateway can still honor the request-level budget.
        return None
    tokens = data.get("tokens") if isinstance(data, dict) else None
    if isinstance(tokens, list) and len(tokens) == 1 and _token_limit(tokens[0]):
        return tokens[0]
    return None


def _body(profile, messages, stream, max_tokens=OUTPUT_TOKENS):
    body = {"model": profile["model"], "messages": messages, "stream": stream,
            "max_tokens": max_tokens, "temperature": 0.2}
    if is_inkling(profile) and profile.get('failure_mode') == 'deep':
        body["reasoning_effort"] = "high"
    elif profile["disable_thinking"] and is_inkling(profile):
        # Inkling's effort hint alone still allows hundreds of reasoning tokens.
        # Keep the visible answer budget independent of llama.cpp's thinking budget.
        body.update(reasoning_effort="none", thinking_budget_tokens=0)
        if token := profile.get("_inkling_review_token"):
            body["logit_bias"] = {str(token): -100}
    elif profile["disable_thinking"]:
        body["chat_template_kwargs"] = {"enable_thinking": False}
    return body


class _VisibleAnswer:
    """Only forward final-answer text, including when tag boundaries split across deltas."""

    def __init__(self, on_text):
        self.on_text = on_text
        self.parts = []
        self.length = 0
        self.pending = ""
        self.end_tag = None

    def add(self, text):
        self.pending += text
        while self.pending:
            tags = (self.end_tag,) if self.end_tag else ("<think>", "<analysis>")
            lower = self.pending.lower()
            hits = [(index, tag) for tag in tags if (index := lower.find(tag)) >= 0]
            if hits:
                index, tag = min(hits)
                if not self.end_tag:
                    self._emit(self.pending[:index])
                self.pending = self.pending[index + len(tag):]
                self.end_tag = None if self.end_tag else "</" + tag[1:]
                continue
            # Hold only suffixes that might become a delimiter at the next callback.
            hold = max((n for tag in tags for n in range(1, len(tag)) if lower.endswith(tag[:n])), default=0)
            cut = len(self.pending) - hold
            if not self.end_tag:
                self._emit(self.pending[:cut])
            self.pending = self.pending[cut:]
            break

    def _emit(self, value):
        if value:
            self.length += len(value)
            if self.length > 32000:
                raise ProviderError("模型回答超过大小限制。")
            self.parts.append(value)
            if self.on_text is not None:
                self.on_text(value)

    def finish(self):
        if not self.end_tag:
            self._emit(self.pending)
        answer = "".join(self.parts).strip()
        if not answer:
            raise ProviderError("模型未返回可显示的回答。")
        return answer


def _finish_reason(reason, max_tokens):
    if reason == "length":
        raise OutputLimitError(max_tokens)
    if reason not in (None, "", "stop"):
        raise ProviderError("模型未正常完成回答。")


def _first_choice(data):
    try:
        choice = data["choices"][0]
        if not isinstance(choice, dict):
            raise ValueError
        return choice
    except (ValueError, KeyError, IndexError, TypeError):
        raise ProviderError("模型未返回可显示的回答。") from None


def _visible_answer(choice, on_text):
    message = choice.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, str):
        raise ProviderError("模型未返回可显示的回答。")
    answer = _VisibleAnswer(on_text)
    answer.add(content)
    return answer.finish()


def _json_answer(data, on_text, max_tokens=OUTPUT_TOKENS):
    choice = _first_choice(data)
    if choice.get("finish_reason") == "length" and on_text is not None:
        # Preserve only visible text, as for SSE. A partial result stays failed.
        try:
            _visible_answer(choice, on_text)
        except ProviderError:
            pass
    _finish_reason(choice.get("finish_reason"), max_tokens)
    return _visible_answer(choice, on_text)


def _events(chunks):
    # SSE payload is UTF-8 and may span transport chunks, CRLF lines, or data fields.
    pending = bytearray()
    fields = []
    event_bytes = 0
    for chunk in chunks:
        pending.extend(chunk)
        lines = pending.split(b"\n")
        pending = lines.pop()
        if len(pending) > 64 * 1024:
            raise ProviderError("模型流式事件超过大小限制。")
        for raw in lines:
            line = bytes(raw).removesuffix(b"\r")
            if not line:
                if fields:
                    yield b"\n".join(fields).decode("utf-8")
                fields, event_bytes = [], 0
            elif line.startswith(b"data:"):
                event_bytes += len(line)
                if event_bytes > 64 * 1024:
                    raise ProviderError("模型流式事件超过大小限制。")
                fields.append(line[5:].removeprefix(b" "))
    if fields or pending.strip():
        raise ProviderUnavailable("模型输出途中断开，请重试。")


def _stream_answer(chunks, on_text, max_tokens=OUTPUT_TOKENS):
    answer = _VisibleAnswer(on_text)
    stopped = False
    # A larger generation can send one or more individual events per token.
    max_events = max(4096, max_tokens * 2)
    for count, event in enumerate(_events(chunks), start=1):
        if count > max_events:
            raise ProviderError("模型流式事件超过数量限制。")
        if event.strip() == "[DONE]":
            return answer.finish()
        packet = json.loads(event)
        if not isinstance(packet, dict) or packet.get("error") or not isinstance(packet.get("choices"), list):
            raise ProviderError("模型返回了无效的流式结果。")
        for choice in packet["choices"]:
            if not isinstance(choice, dict):
                raise ProviderError("模型返回了无效的流式结果。")
            if choice.get("index", 0) != 0:
                continue
            reason = choice.get("finish_reason")
            _finish_reason(reason, max_tokens)
            delta = choice.get("delta", {})
            if not isinstance(delta, dict):
                raise ProviderError("模型返回了无效的流式结果。")
            text = delta.get("content")
            if text is not None:
                if not isinstance(text, str) or (text and stopped):
                    raise ProviderError("模型返回了无效的流式结果。")
                answer.add(text)
            stopped = stopped or reason == "stop"
    if stopped:
        return answer.finish()
    raise ProviderUnavailable("模型输出途中断开，请重试。")


def complete(profile, messages):
    data = _request(profile, "/chat/completions", _body(profile, messages, False))
    return _json_answer(data, None)


def complete_stream(profile, messages, on_text, *, max_tokens=OUTPUT_TOKENS):
    """Publish visible deltas and return the completed answer. Never retry partial inference."""
    deadline = time.monotonic() + profile["timeout"]
    try:
        return _request(profile, "/chat/completions", _body(profile, messages, True, max_tokens),
                        on_text=on_text, deadline=deadline)
    except _StreamingUnsupported:
        body = _body(profile, messages, False, max_tokens)
        # JSON is the API default, including older servers that reject the field altogether.
        del body["stream"]
        data = _request(profile, "/chat/completions", body, deadline=deadline)
        return _json_answer(data, on_text, max_tokens)


def generation_test(profile):
    """Generate from a fixed prompt and expose diagnostics without response text."""
    messages = [{"role": "user", "content": "Reply with exactly OK and nothing else."}]
    data = _request(profile, "/chat/completions", _body(profile, messages, False))
    choice = _first_choice(data)
    reason = choice.get("finish_reason")
    usage = data.get("usage")
    usage = usage if isinstance(usage, dict) else {}
    details = usage.get("completion_tokens_details")
    details = details if isinstance(details, dict) else {}

    def safe_count(value):
        return value if type(value) is int and 0 <= value < 2**53 else None

    visible_chars = 0
    message = ""
    try:
        visible_chars = len(_visible_answer(choice, None))
    except ProviderError as error:
        message = str(error)
    try:
        _finish_reason(reason, OUTPUT_TOKENS)
    except ProviderError as error:
        message = str(error)
    known_reason = reason if reason in ("stop", "length", "content_filter", "tool_calls", "function_call") else None
    return {"ok": not message, "finish_reason": known_reason,
            "max_tokens": OUTPUT_TOKENS, "prompt_tokens": safe_count(usage.get("prompt_tokens")),
            "completion_tokens": safe_count(usage.get("completion_tokens")),
            "reasoning_tokens": safe_count(details.get("reasoning_tokens")),
            "visible_chars": visible_chars, "message": message}
