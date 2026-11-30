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
        for invalid in (True, "", 1023, 10**8):
            with self.assertRaises(ValueError):
                provider.validate_profile({**profile, "context_limit":invalid}, {})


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
        self.assertEqual(provider.complete_stream(self.profile, [], visible.append), "answer")
        self.assertEqual(visible, ["answer"])
        self.assertEqual([r[-1].get("stream") for r in self.requests], [True, True, None])
