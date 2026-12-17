import json
import os
import sqlite3
import threading
import time
import unittest
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from app.bootstrap import ai_provider as provider


class ModelConfigurationTests(unittest.TestCase):
    def setUp(self):
        # Only the configuration row is needed for these tests. Keep unit tests
        # independent of the platform DB and of any installed model service.
        memory = sqlite3.connect(":memory:")
        self.addCleanup(memory.close)
        memory.execute("CREATE TABLE settings(name TEXT PRIMARY KEY, revision INTEGER, payload BLOB)")
        class Store:
            execute = memory.execute

            def replace(self, table, columns, values):
                memory.execute("INSERT OR REPLACE INTO settings VALUES (?,?,?)", values)

        @contextmanager
        def store(namespace):
            with memory:
                yield Store()

        self.enterContext(patch.object(provider, "gauss_store", store))
        self.enterContext(patch.dict(os.environ, {"WFS_CONNECTIONS_KEY":"unit-test-key"}))

    def test_independent_diagnosis_limit_preserves_old_clients(self):
        form = provider.public(provider.saved())
        profile = form['profiles'][0]
        self.assertEqual(profile.pop('failure_output_tokens'), 2048)
        self.assertEqual(provider.validate_profile(profile, {'failure_output_tokens': 4096})['failure_output_tokens'], 4096)
        profile['failure_output_tokens'] = 3072
        saved = provider.save(form)['profiles'][0]
        self.assertEqual(saved['failure_output_tokens'], 3072)
        self.assertEqual(saved['review_output_tokens'], 1600)
        for invalid in (True, 255, 8193):
            with self.assertRaises(ValueError):
                provider.validate_profile({**profile, 'failure_output_tokens': invalid}, {})

    def test_diagnosis_settings_are_per_profile_and_preserved_by_older_clients(self):
        form = provider.public(provider.saved())
        self.assertTrue(form['failure_template']['default'])
        profile = form['profiles'][0]
        profile.update(failure_prompt='只回答位置。\r\n保留 {{原文}}', failure_mode='inherit')
        form['profiles'].append({**profile, 'id':'b', 'failure_prompt':form['failure_template']['default']})
        form['failure_template']['prefix'] = 'untrusted'
        updated = provider.save(form)
        self.assertNotEqual(updated['failure_template']['prefix'], 'untrusted')
        self.assertEqual(updated['profiles'][1]['failure_prompt'], '')
        del updated['profiles'][0]['failure_prompt'], updated['profiles'][0]['failure_mode']
        saved = provider.save(updated)['profiles'][0]
        self.assertEqual(saved['failure_prompt'], '只回答位置。\n保留 {{原文}}')
        self.assertEqual(saved['failure_mode'], 'inherit')
        for invalid in (None, 1, '\0', 'x'*1001):
            with self.assertRaises(ValueError):
                provider.validate_profile({**profile, 'failure_prompt':invalid}, {})
        with self.assertRaises(ValueError):
            provider.validate_profile({**profile, 'failure_mode':'bad'}, {})

    def test_cpu_model_generation_timeout(self):
        profile = provider.defaults()['profiles'][0]
        self.assertEqual(provider.validate_profile({**profile, 'timeout': 600}, {})['timeout'], 600)
        for value in (4, 601, 600.0, True):
            with self.assertRaises(ValueError):
                provider.validate_profile({**profile, 'timeout': value}, {})

    def test_offline_switching_and_encrypted_keys(self):
        form = provider.public(provider.saved())
        self.assertIsNone(provider.active_profile())
        first = form["profiles"][0]
        first["api_key"] = "model-test-credential"
        form["profiles"].append({**first, "id":"other", "model":"model-27b",
                                 "base_url":"http://127.0.0.1:1", "api_key":""})
        form.update(enabled=True, active_id="other")
        with patch.object(provider, "_request", side_effect=AssertionError("save contacted model")):
            updated = provider.save(form)
        self.assertEqual(provider.active_profile()["model"], "model-27b")
        self.assertNotIn("api_key", updated["profiles"][0])
        self.assertTrue(updated["profiles"][0]["api_key_set"])
        with provider.gauss_store("publishing") as db:
            ciphertext = db.execute("SELECT payload FROM settings WHERE name=?", ("ai-models",)).fetchone()[0]
        self.assertNotIn(b"model-test-credential", ciphertext)
        with self.assertRaises(provider.SettingsConflict):
            provider.save(form)
        updated["active_id"] = first["id"]
        updated = provider.save(updated)
        self.assertEqual(provider.active_profile()["api_key"], first["api_key"])
        updated["profiles"][0]["base_url"] = "http://new.example/v1"
        with self.assertRaisesRegex(ValueError, "重新填写密钥"):
            provider.save(updated)
        updated["profiles"][0]["clear_key"] = True
        self.assertFalse(provider.save(updated)["profiles"][0]["api_key_set"])

    def test_admin_route_requires_admin_even_without_outer_role_gate(self):
        from flask import Flask, g
        from app.api.ai_config import blueprint
        app = Flask(__name__)
        app.register_blueprint(blueprint)
        @app.before_request
        def viewer():
            g.identity = {"role":"viewer"}
        client = app.test_client()
        with patch.object(provider, "saved", side_effect=AssertionError("read before admin check")):
            self.assertEqual(client.get("/api/admin/ai-config").status_code, 403)
            self.assertEqual(client.get("/api/admin/ai-config/context?profile_id=local-qwen").status_code, 403)
            self.assertEqual(client.get("/api/admin/ai-config/metrics").status_code, 403)
            self.assertEqual(client.post("/api/admin/ai-config/test", json={}).status_code, 403)
            self.assertEqual(client.post("/api/admin/ai-config", json={}).status_code, 403)

    def test_context_route_checks_only_requested_saved_profile_and_leaves_settings_untouched(self):
        from flask import Flask, g
        from app.api.ai_config import blueprint
        app = Flask(__name__)
        app.register_blueprint(blueprint)
        @app.before_request
        def admin():
            g.identity = {"role":"admin"}

        form = provider.public(provider.saved())
        form["profiles"].append({**form["profiles"][0], "id":"other", "model":"model-27b", "api_key":"private"})
        settings = provider.save(form)
        client = app.test_client()
        with patch.object(provider, "_request", return_value={"data":[{"id":"model-27b", "max_model_len":16384}]}) as fetch:
            self.assertEqual(client.get("/api/admin/ai-config/context?profile_id=unknown").status_code, 400)
            self.assertEqual(client.get("/api/admin/ai-config/context?profile_id=other&revision=invalid").status_code, 400)
            self.assertEqual(client.get("/api/admin/ai-config/context?profile_id=other&revision=0").status_code, 409)
            fetch.assert_not_called()
            response = client.get("/api/admin/ai-config/context?profile_id=other&revision=1")
            self.assertEqual(response.get_json()["data"], {"model":"model-27b", "context_window":16384})
            self.assertEqual(fetch.call_args.args[0]["api_key"], "private")
        with patch.object(provider, "_request", side_effect=provider.ProviderError("offline")):
            self.assertEqual(client.get("/api/admin/ai-config/context?profile_id=other").status_code, 503)
            self.assertEqual(client.get("/api/admin/ai-config").get_json()["data"], settings)

    def test_configured_review_limit_cannot_exceed_reported_slot(self):
        form = provider.defaults()
        form["profiles"][0]["context_limit"] = 12000
        profile = provider.save(form)["profiles"][0]
        with patch.object(provider, "_probe_profile", return_value={"context_window":8192}):
            self.assertEqual(provider.review_window(profile), (8192, "reported"))
            self.assertEqual(provider.review_window({**profile, "context_limit":5000}), (5000, "configured"))
        with patch.object(provider, "_probe_profile", side_effect=provider.ProviderError("offline")):
            self.assertEqual(provider.review_window(profile), (12000, "configured"))
            self.assertEqual(provider.review_window({}), (4096, "fallback"))
        with patch.object(provider, "_probe_profile", side_effect=provider.ProviderUnavailable("offline")):
            with self.assertRaises(provider.ProviderUnavailable):
                provider.review_window(profile)
        for invalid in (True, "", 1023, 10**8):
            with self.assertRaises(ValueError):
                provider.validate_profile({**profile, "context_limit":invalid}, {})

    def test_review_output_budget_defaults_for_legacy_profiles_and_preserves_updates(self):
        legacy = provider.defaults()
        del legacy["profiles"][0]["review_output_tokens"]
        payload = provider._cipher("ai-models").encrypt(json.dumps(legacy).encode())
        with provider.gauss_store("publishing") as db:
            db.replace("settings", ("name", "revision", "payload"), ("ai-models", 1, payload))

        saved = provider.saved_profile("local-qwen", {"revision": 1})
        self.assertEqual(provider.review_output_tokens(saved), 1600)
        self.assertIsNone(provider.active_profile())
        form = provider.public(provider.saved())
        form["profiles"][0]["review_output_tokens"] = 2300
        current = provider.save(form)
        del current["profiles"][0]["review_output_tokens"]
        current = provider.save(current)
        self.assertEqual(current["profiles"][0]["review_output_tokens"], 2300)
        self.assertEqual(provider.saved_profile("local-qwen", {"revision": 3})["review_output_tokens"], 2300)
        with self.assertRaises(provider.SettingsConflict):
            provider.saved_profile("local-qwen", {"revision": 1})
        for invalid in (True, None, "1600", 255, 8193):
            with self.subTest(value=invalid), self.assertRaisesRegex(ValueError, "代码审阅输出上限"):
                provider.validate_profile({**saved, "review_output_tokens": invalid}, {})


class ModelTransportTests(unittest.TestCase):
    def setUp(self):
        self.requests = []
        received = self.requests
        test = self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                received.append(self.path)
                if hasattr(test, "metadata"):
                    status, data = test.metadata[self.path]
                    self.send_response(status)
                    self.end_headers()
                    self.wfile.write(json.dumps(data).encode())
                    return
                if self.path == "/wrong/models":
                    self.send_response(302)
                    self.send_header("Location", "/v1/models")
                    self.end_headers()
                    return
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"data":[{"id":"local-test"}]}')

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                received.append((self.path, self.headers.get("Authorization"), body))
                if hasattr(test, "reply"):
                    test.reply(self, body)
                    return
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"choices":[{"message":{"content":"hello"},"finish_reason":"stop"}]}')

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.profile = {**provider.defaults()["profiles"][0], "model":"local-test", "api_key":"secret",
                        "base_url":f"http://127.0.0.1:{server.server_port}/v1"}

    def test_busy_scheduler_prevents_inference_and_interrupts_silent_model(self):
        active = threading.Event()
        with patch('app.bootstrap.global_vars.runnings.count', side_effect=active.is_set), \
                patch.object(provider.os, 'getloadavg', return_value=(0, 0, 0), create=True):
            active.set()
            with self.assertRaises(provider.InferenceDeferred):
                provider.complete_stream(self.profile, [], lambda text: None)
            self.assertEqual(self.requests, [])
            active.clear()

            def silent(handler, body):
                active.set()
                handler.connection.settimeout(4)
                handler.connection.recv(1)

            self.reply = silent
            start = time.monotonic()
            with self.assertRaises(provider.InferenceDeferred):
                provider.complete_stream(self.profile, [], lambda text: None)
            self.assertLess(time.monotonic() - start, 3)
            self.assertEqual(len(self.requests), 1)

    def test_actual_probe_and_chat_payload(self):
        form = {"revision":0, "profile":self.profile}
        with patch.object(provider, "saved", return_value=provider.defaults()):
            self.assertEqual(provider.probe(form), {"model":"local-test", "context_window":None})
            with self.assertRaisesRegex(provider.ProviderError, "模型列表"):
                provider.probe({**form, "profile":{**self.profile, "model":"missing"}})
        self.assertEqual(provider.complete(self.profile, [{"role":"user","content":"test"}]), "hello")
        path, auth, body = self.requests[-1]
        self.assertEqual((path, auth), ("/v1/chat/completions", "Bearer secret"))
        self.assertEqual(body["chat_template_kwargs"], {"enable_thinking":False})
        provider.complete({**self.profile, "disable_thinking":False}, [])
        self.assertNotIn("chat_template_kwargs", self.requests[-1][-1])

    def test_inkling_review_token_must_be_single_and_obey_dispatch_guards(self):
        profile = dict(self.profile, model="Inkling-2", base_url=self.profile["base_url"].replace("/v1", "/local/v1"))
        def reply(handler, body):
            handler.send_response(200)
            handler.end_headers()
            handler.wfile.write(b'{"tokens":[123]}')
        self.reply = reply
        self.assertEqual(provider.inkling_review_token(profile), 123)
        self.assertEqual(self.requests[0][0], "/local/tokenize")
        self.assertEqual(self.requests[0][2], {"content":"<|content_thinking|>","parse_special":True,"add_special":False})
        for tokens in (None, [], [1, 2], [True], [-1], ["123"]):
            with patch.object(provider, "_request", return_value={"tokens":tokens}):
                self.assertIsNone(provider.inkling_review_token(profile))
        with patch.object(provider, "_request", side_effect=provider.ProviderError("404")):
            self.assertIsNone(provider.inkling_review_token(profile))
        with patch.object(provider, "_request", side_effect=provider.InferenceDeferred()):
            with self.assertRaises(provider.InferenceDeferred):
                provider.inkling_review_token(profile)

    def test_context_uses_selected_models_runtime_limit_without_inference(self):
        for fields, expected in [({"owned_by":"llamacpp", "context_length":262144,
                                  "meta":{"n_ctx":8192, "n_ctx_train":262144}}, 8192),
                                 ({"max_model_len":32768}, 32768), ({"context_length":16384}, 16384),
                                 ({"max_model_len":True, "context_length":-1}, None)]:
            with self.subTest(fields=fields):
                self.requests.clear()
                self.metadata = {"/v1/models": (200, {"data":[{"id":"another", "max_model_len":128},
                                                            {"id":"local-test", **fields}]})}
                self.assertEqual(provider._probe_profile(self.profile)["context_window"], expected)
                self.assertEqual(self.requests, ["/v1/models"])

    def test_legacy_llama_props_confirms_model_within_proxy_prefix(self):
        profile = {**self.profile, "base_url":self.profile["base_url"].replace("/v1", "/inference/v1")}
        models = {"data":[{"id":"local-test", "owned_by":"llamacpp", "meta":{"n_ctx_train":262144}}]}
        props = {"model_alias":"local-test", "total_slots":4, "default_generation_settings":{"n_ctx":4096}}
        for status, data, expected in [(200, props, 4096), (200, {**props, "model_alias":"different"}, None),
                                       (200, {**props, "default_generation_settings":{}}, None), (404, {}, None)]:
            with self.subTest(status=status, props=data):
                self.requests.clear()
                self.metadata = {"/inference/v1/models":(200, models), "/inference/props":(status, data)}
                self.assertEqual(provider._probe_profile(profile)["context_window"], expected)
                self.assertEqual(self.requests, ["/inference/v1/models", "/inference/props"])

    def test_redirect_is_not_followed(self):
        profile = {**self.profile, "base_url": self.profile["base_url"].replace("/v1", "/wrong")}
        with self.assertRaisesRegex(provider.ProviderError, "HTTP 302"):
            provider._request(profile, "/models")
        self.assertEqual(self.requests, ["/wrong/models"])

    def test_only_temporary_http_errors_signal_provider_outage(self):
        for status, temporary in ((401, False), (422, False), (429, True), (502, True), (503, True)):
            with self.subTest(status=status):
                def reply(handler, _body):
                    handler.send_response(status)
                    handler.end_headers()
                self.reply = reply
                with self.assertRaisesRegex(provider.ProviderError, f'HTTP {status}') as error:
                    provider.complete(self.profile, [])
                self.assertEqual(isinstance(error.exception, provider.ProviderUnavailable), temporary)

    def test_exhausted_review_budget_stops_before_opening_a_connection(self):
        expired = {**self.profile, '_review_deadline': time.monotonic() - 1}
        with self.assertRaises(provider.ReviewDeadline):
            provider.complete_stream(expired, [], lambda _: None)
        self.assertEqual(self.requests, [])

    def test_incremental_chinese_answer_hides_reasoning_and_arrives_before_completion(self):
        visible = []
        received_prefix = threading.Event()
        def reply(handler, _body):
            handler.send_response(200)
            handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
            handler.end_headers()
            def event(delta, reason=None):
                data = {"choices":[{"index":0, "delta":delta, "finish_reason":reason}]}
                # Deliberately cut a UTF-8 code point across network writes.
                line = ("data: " + json.dumps(data, ensure_ascii=False) + "\r\n\r\n").encode()
                cut = next((i+1 for i, c in enumerate(line) if c > 127), 9)
                handler.wfile.write(line[:cut])
                handler.wfile.write(line[cut:])
                handler.wfile.flush()
            event({"reasoning_content":"private", "role":"assistant"})
            event({"content":"<thi"})
            event({"content":"nk>private</th"})
            event({"content":"ink>中文"})
            if not received_prefix.wait(2):
                return
            event({"content":"回答"})
            event({}, "stop")
            handler.wfile.write(b"data: [DONE]\r\n\r\n")
        self.reply = reply
        def append(text):
            visible.append(text)
            received_prefix.set()
        answer = provider.complete_stream(self.profile, [], append)
        self.assertEqual(visible, ["中文", "回答"])
        self.assertEqual(answer, "".join(visible))
        self.assertIs(self.requests[0][-1]["stream"], True)

    def test_truncated_stream_does_not_complete_or_repeat_inference(self):
        def reply(handler, body):
            handler.send_response(200)
            handler.send_header("Content-Type", "text/event-stream")
            handler.end_headers()
            handler.wfile.write(b'data: {"choices":[{"delta":{"content":"incomplete"}}]}\n\n')
        self.reply = reply
        visible = []
        with self.assertRaisesRegex(provider.ProviderError, "断开"):
            provider.complete_stream(self.profile, [], visible.append)
        self.assertEqual(visible, ["incomplete"])
        self.assertEqual(len(self.requests), 1)

    def test_stalled_stream_obeys_the_total_deadline(self):
        stop = threading.Event()
        def reply(handler, _body):
            handler.send_response(200)
            handler.send_header("Content-Type", "text/event-stream")
            handler.end_headers()
            try:
                while not stop.wait(.02):
                    handler.wfile.write(b": heartbeat\n\n")
            except OSError:
                pass
        self.reply = reply
        start = time.monotonic()
        try:
            with self.assertRaises(provider.ProviderError):
                provider.complete_stream({**self.profile, "timeout": .25}, [], self.fail)
        finally:
            stop.set()
        self.assertLess(time.monotonic() - start, 2)

    def test_stream_compatibility_with_json_only_servers(self):
        visible = []
        # Some services accept stream=true and simply return a complete message.
        self.assertEqual(provider.complete_stream(self.profile, [], visible.append), "hello")
        self.assertEqual(visible, ["hello"])
        def reply(handler, body):
            handler.send_response(422 if "stream" in body else 200)
            handler.send_header("Content-Type", "application/json")
            handler.end_headers()
            if "stream" in body:
                handler.wfile.write(b'{"error":{"param":"stream","message":"stream not supported"}}')
            else:
                handler.wfile.write(b'{"choices":[{"message":{"content":"<think>secret</think>answer"}}]}')
        self.reply = reply
        visible.clear()
        self.assertEqual(provider.complete_stream(self.profile, [], visible.append, max_tokens=1600), "answer")
        self.assertEqual(visible, ["answer"])
        self.assertEqual([r[-1].get("stream") for r in self.requests], [True, True, None])
        self.assertEqual([r[-1]["max_tokens"] for r in self.requests], [600, 1600, 1600])

    def test_output_limit_precedes_missing_final_content_in_json_and_sse(self):
        for content_type, body in [
            ("application/json", b'{"choices":[{"message":{"content":null},"finish_reason":"length"}]}'),
            ("text/event-stream", b'data: {"choices":[{"delta":{},"finish_reason":"length"}]}\n\n'),
        ]:
            def reply(handler, _body):
                handler.send_response(200)
                handler.send_header("Content-Type", content_type)
                handler.end_headers()
                handler.wfile.write(body)
            self.reply = reply
            with self.subTest(content_type=content_type), self.assertRaisesRegex(provider.OutputLimitError, "1500 tokens") as error:
                provider.complete_stream(self.profile, [], self.fail, max_tokens=1500)
            self.assertEqual(error.exception.max_tokens, 1500)
        self.assertEqual(len(self.requests), 2)

    def test_larger_review_budget_accepts_bounded_per_token_events(self):
        def reply(handler, _body):
            handler.send_response(200)
            handler.send_header("Content-Type", "text/event-stream")
            handler.end_headers()
            reasoning = {"choices": [{"delta": {"reasoning_content": "hidden"}}], "padding": "p" * 260}
            packet = ("data: " + json.dumps(reasoning) + "\n\n").encode()
            handler.wfile.write(packet * 4200)
            handler.wfile.write(b'data: {"choices":[{"delta":{"content":"OK"},"finish_reason":"stop"}]}\n\n')
        self.reply = reply
        visible = []
        self.assertEqual(provider.complete_stream(self.profile, [], visible.append, max_tokens=4600), "OK")
        self.assertEqual(visible, ["OK"])

    def test_generation_test_reports_usage_and_discards_output(self):
        def reply(handler, _body):
            handler.send_response(200)
            handler.end_headers()
            handler.wfile.write(json.dumps(result).encode())
        self.reply = reply
        result = {"choices": [{"message": {"content": "<think>provider detail</think>OK",
                                           "reasoning_content": "separate provider detail"},
                                "finish_reason": "stop"}],
                  "usage": {"prompt_tokens": 12, "completion_tokens": 3,
                            "completion_tokens_details": {"reasoning_tokens": 0}}}
        self.assertEqual(provider.generation_test(self.profile), {
            "ok": True, "finish_reason": "stop", "max_tokens": 600, "prompt_tokens": 12,
            "completion_tokens": 3, "reasoning_tokens": 0, "visible_chars": 2, "message": "",
        })
        self.assertEqual(len(self.requests), 1)
        path, _, sent = self.requests[-1]
        self.assertEqual(path, "/v1/chat/completions")
        self.assertIs(sent["stream"], False)
        self.assertEqual(sent["max_tokens"], 600)

        result["choices"] = [{"message": {"content": None}, "finish_reason": "length"}]
        result["usage"] = {"prompt_tokens": True, "completion_tokens": 600}
        truncated = provider.generation_test(self.profile)
        self.assertFalse(truncated["ok"])
        self.assertEqual(truncated["finish_reason"], "length")
        self.assertIn("600 tokens", truncated["message"])
        self.assertIsNone(truncated["prompt_tokens"])
        self.assertIsNone(truncated["reasoning_tokens"])
        self.assertEqual(truncated["completion_tokens"], 600)
        self.assertEqual(truncated["visible_chars"], 0)

        result["choices"] = [{"message": {"content": "OK"}}]
        result.pop("usage")
        unreported = provider.generation_test(self.profile)
        self.assertTrue(unreported["ok"])
        self.assertIsNone(unreported["finish_reason"])
        self.assertIsNone(unreported["completion_tokens"])
