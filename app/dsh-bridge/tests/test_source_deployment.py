import asyncio
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

APP = Path(__file__).resolve().parents[2]
ROOT = APP.parent
sys.path[:0] = [str(APP / "dsh-bridge"), str(APP), str(ROOT)]
import httpx
from fastapi.testclient import TestClient
import native_backend
import text_provider
import server
import ui.server as ui
from source_runtime import select_device, pipeline_config
import run

HTTP_CLIENT = httpx.Client
ASYNC_CLIENT = httpx.AsyncClient


class NativeBackendTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / "conversation.json"
        self.calls = []

    def tearDown(self):
        self.directory.cleanup()

    def transport(self, request):
        self.calls.append(request)
        return httpx.Response(200, json={"choices": [{"message": {"content": "你好，小林。"}}]})

    def complete(self, **kwargs):
        options = dict(path=self.path, base_url="http://localhost:11434/v1", api_key="",
                       model="my-local-model", persona="测试人设", prompt="我叫小林", auth_mode="none")
        options.update(kwargs)
        with patch.object(text_provider.httpx, "Client", side_effect=lambda **kw: HTTP_CLIENT(
                transport=httpx.MockTransport(self.transport), **kw)):
            return native_backend.complete(**options)

    def test_local_server_omits_authorization_and_persists_no_secret(self):
        session, answer = self.complete(api_key="unused-secret")
        self.assertEqual(answer, "你好，小林。")
        self.assertNotIn("authorization", self.calls[0].headers)
        self.assertEqual(self.calls[0].url.path, "/v1/chat/completions")
        self.assertNotIn("unused-secret", self.path.read_text(encoding="utf-8"))
        self.assertEqual(native_backend.load_history(self.path)["session_id"], session)

    def test_api_auth_and_generation_options(self):
        self.complete(auth_mode="api_key", api_key="test-secret", temperature=0.7, max_tokens=99)
        self.assertEqual(self.calls[0].headers["authorization"], "Bearer test-secret")
        body = json.loads(self.calls[0].content)
        self.assertEqual(body["max_tokens"], 99)
        self.assertEqual(body["temperature"], 0.7)

    def test_restart_restores_context_and_model_switch_keeps_lineage(self):
        first, _ = self.complete()
        second, _ = self.complete(model="other-model", prompt="我叫什么？")
        self.assertEqual(first, second)
        messages = json.loads(self.calls[1].content)["messages"]
        self.assertEqual(messages[1], {"role": "user", "content": "我叫小林"})
        self.assertEqual(messages[-1]["content"], "我叫什么？")

    def test_lan_endpoint_switch_keeps_local_history_and_does_not_leak_stale_key(self):
        first, _ = self.complete()
        second, _ = self.complete(base_url='http://192.168.50.10:11434/v1',
                                  model='lan-fixture-model', api_key='stale-key', prompt='继续上一轮。')
        self.assertEqual(first, second)
        request = self.calls[-1]
        self.assertEqual(str(request.url), 'http://192.168.50.10:11434/v1/chat/completions')
        self.assertNotIn('authorization', request.headers)
        messages = json.loads(request.content)['messages']
        self.assertEqual(messages[1]['content'], '我叫小林')
        self.assertEqual(messages[-1]['content'], '继续上一轮。')
        self.assertNotIn('stale-key', self.path.read_text(encoding='utf-8'))

    def test_failed_response_does_not_advance_history(self):
        self.complete()
        before = self.path.read_bytes()
        self.transport = lambda request: httpx.Response(401, json={"error": "private server details"})
        with self.assertRaises(server.HTTPException) as error:
            self.complete()
        self.assertEqual(error.exception.status_code, 502)
        self.assertNotIn("private server details", error.exception.detail)
        self.assertEqual(before, self.path.read_bytes())

    def test_failed_atomic_write_preserves_history(self):
        self.complete()
        before = self.path.read_bytes()
        with patch("memory.os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(server.HTTPException):
                self.complete()
        self.assertEqual(before, self.path.read_bytes())

    def test_corrupt_history_blocks_instead_of_silently_resetting(self):
        self.path.write_text('{"session_id":"old","turns":"broken"}', encoding="utf-8")
        with self.assertRaises(server.HTTPException) as error:
            self.complete()
        self.assertEqual(error.exception.status_code, 503)
        self.assertEqual(self.calls, [])

    def test_missing_api_key_rejected_before_network(self):
        with self.assertRaises(server.HTTPException):
            self.complete(auth_mode="api_key")
        self.assertEqual(self.calls, [])

    def test_context_is_bounded_without_truncating_disk_archive(self):
        for number in range(15):
            self.complete(prompt=f"第 {number} 轮")
        self.assertEqual(len(native_backend.load_history(self.path)["turns"]), 15)
        self.assertEqual(len(json.loads(self.calls[-1].content)["messages"]), 27)


class ProviderTests(unittest.TestCase):
    def test_explicit_lan_provider_uses_same_bridge_without_real_network(self):
        provider = self.action(baseUrl='http://192.168.50.10:11434/v1',
                               model='lan-fixture-model', label='Mac 推理服务')["providers"][0]
        self.assertTrue(ui.provider_is_configured(provider))
        _, headers = ui.llm_completion_target(provider)
        self.assertEqual(headers['X-Upstream-Base-Url'], 'http://192.168.50.10:11434/v1')
        self.assertEqual(headers['X-Upstream-Auth-Mode'], 'none')
        self.assertNotIn('Authorization', headers)

    def test_local_ollama_qwen_disables_reasoning_without_affecting_other_services(self):
        for url, model, expected in [
            ("http://127.0.0.1:11434/v1", "qwen3.5:4b", "none"),
            ("http://localhost:11434/v1", "qwen3.5:9b", "none"),
            ("http://localhost:1234/v1", "qwen3.5:4b", None),
            ("https://example.com/v1", "qwen3.5:4b", None),
            ("http://localhost:11434/v1", "other-model", None),
        ]:
            with self.subTest(url=url, model=model):
                calls = []
                def transport(request):
                    calls.append(json.loads(request.content))
                    return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})
                with patch.object(text_provider.httpx, "Client", side_effect=lambda **kw: HTTP_CLIENT(
                        transport=httpx.MockTransport(transport), **kw)):
                    text_provider.generate(base_url=url, api_key="", model=model, messages=[], auth_mode="none")
                self.assertEqual(calls[0].get("reasoning_effort"), expected)

    def action(self, **kwargs):
        payload = dict(baseUrl="http://127.0.0.1:11434/v1", model="my-model", label="本地模型",
                       authRequired=False)
        payload.update(kwargs)
        with patch.object(ui, "read_llm_provider_config", return_value={"active": "", "providers": []}):
            return ui.apply_provider_action(payload)

    def test_local_no_key_can_be_saved_and_forwarded(self):
        provider = self.action()["providers"][0]
        self.assertTrue(ui.provider_is_configured(provider))
        self.assertEqual(ui.llm_completion_target(provider)[1]["X-Upstream-Auth-Mode"], "none")
        self.assertNotIn("Authorization", ui.llm_completion_target(provider)[1])
        provider["api_key"] = "stale-key-not-for-local-service"
        self.assertNotIn("Authorization", ui.llm_completion_target(provider)[1])

    def test_remote_provider_still_requires_key_by_default(self):
        with self.assertRaises(ValueError):
            self.action(authRequired=True)

    def test_official_deepseek_cannot_be_saved_as_anonymous(self):
        with self.assertRaisesRegex(ValueError, "DeepSeek"):
            self.action(baseUrl="https://api.deepseek.com/v1", authRequired=False, apiKey="test")

    def test_old_provider_format_keeps_key_requirement(self):
        self.assertFalse(ui.provider_is_configured({"model": "test", "base_url": "http://localhost/v1"}))

    def test_switch_never_stops_user_managed_model(self):
        with patch.object(ui, "local_llm_process", None), patch.object(ui, "startup_local_llm_pid", 0), \
                patch.object(ui, "stop_local_llm", new_callable=AsyncMock) as stop:
            asyncio.run(ui.apply_llm_provider_runtime({}))
            stop.assert_not_called()


class SourceIntegrationTests(unittest.TestCase):
    def test_ui_to_bridge_to_local_model_and_reset(self):
        with tempfile.TemporaryDirectory() as directory:
            config = {"backend": "native", "native_home": directory, "model": "test"}
            provider = {"base_url": "http://localhost:11434/v1", "api_key": "", "model": "test", "auth_mode": "none"}
            upstream_requests = []

            def upstream(request):
                upstream_requests.append(request)
                return httpx.Response(200, json={"choices": [{"message": {"content": "测试回复"}}]})

            client = TestClient(ui.app)
            with patch.object(server, "_cfg", config), patch.object(server, "_store", None), \
                    patch.object(ui, "active_llm_provider", return_value=provider), \
                    patch.object(ui, "lipsync_enabled", return_value=False), \
                    patch.object(ui.affinity, "record_turn"), \
                    patch.object(server._memory_jobs, "submit"), \
                    patch.object(httpx, "Client", side_effect=lambda **kw: HTTP_CLIENT(transport=httpx.MockTransport(upstream), **kw)), \
                    patch.object(httpx, "AsyncClient", side_effect=lambda **kw: ASYNC_CLIENT(transport=httpx.ASGITransport(app=server.app), **kw)):
                response = client.post("/api/llm/v1/chat/completions", json={
                    "messages": [{"role": "user", "content": "你好"}], "stream": False})
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()["choices"][0]["message"]["content"], "测试回复")
                self.assertNotIn("authorization", upstream_requests[0].headers)
                self.assertEqual(server.memory_status()["turns"], 1)
                bridge_client = TestClient(server.app)
                stream = bridge_client.post("/v1/chat/completions", headers={
                    "X-Upstream-Base-Url": provider["base_url"], "X-Upstream-Auth-Mode": "none"},
                    json={"model": "test", "messages": [{"role": "user", "content": "再来一句"}], "stream": True})
                self.assertIn("data: [DONE]", stream.text)
                server.reset()
                self.assertEqual(server.memory_status()["turns"], 0)
                self.assertTrue(list(Path(directory).glob("archive-*.json")))
            client.close()

    def test_device_detection_and_explicit_unavailable_device(self):
        for cuda, mps, expected in ((True, True, "cuda"), (False, True, "mps"), (False, False, "cpu")):
            fake = SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: cuda),
                                   backends=SimpleNamespace(mps=SimpleNamespace(is_available=lambda: mps)))
            self.assertEqual(select_device("auto", fake), expected)
            self.assertEqual(select_device("cpu", fake), "cpu")
        with self.assertRaises(ValueError):
            select_device("cuda", fake)

    def test_config_uses_absolute_paths_and_platform_device(self):
        config = pipeline_config(ROOT, "mps")
        self.assertEqual(config["stt_device"], "mps")
        self.assertEqual(config["stt_torch_dtype"], "float32")
        self.assertTrue(Path(config["vad_model_repo"]).is_absolute())
        self.assertIn("7860/api/llm/v1", config["responses_api_base_url"])

    def test_native_core_does_not_require_torch_dsh_or_wsl(self):
        self.assertEqual(run.preflight(False, "native", None), [])
        self.assertIn("127.0.0.1", run.environment("native")["NO_PROXY"])

    def test_provider_probe_calls_saved_upstream_without_writing_memory(self):
        provider = {"base_url": "https://api.deepseek.com/v1", "api_key": "fake-test-key",
                    "model": "deepseek-flash", "auth_mode": "api_key"}
        calls = []

        def upstream(request):
            calls.append(request)
            return httpx.Response(200, json={"choices": [{"message": {"content": "OK", "reasoning_content": "not spoken"}}]})

        client = TestClient(ui.app)
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(server, "_cfg", {"backend": "native", "native_home": directory}), \
                patch.object(ui, "active_llm_provider", return_value=provider), \
                patch.object(ui.affinity, "record_turn") as affinity, \
                patch.object(httpx, "Client", side_effect=lambda **kw: HTTP_CLIENT(transport=httpx.MockTransport(upstream), **kw)), \
                patch.object(httpx, "AsyncClient", side_effect=lambda **kw: ASYNC_CLIENT(transport=httpx.ASGITransport(app=server.app), **kw)):
            response = client.post("/api/llm-provider/test")
            self.assertEqual(response.status_code, 200, response.text)
            result = response.json()
            self.assertEqual(result["reply"], "OK")
            self.assertEqual(result["protocol"], "chat-completions")
            self.assertNotIn("fake-test-key", response.text)
            self.assertNotIn("not spoken", response.text)
            self.assertEqual(list(Path(directory).iterdir()), [])
            affinity.assert_not_called()
        self.assertEqual(calls[0].url, "https://api.deepseek.com/v1/chat/completions")
        self.assertEqual(calls[0].headers["authorization"], "Bearer fake-test-key")
        self.assertFalse(json.loads(calls[0].content)["stream"])
        self.assertEqual(json.loads(calls[0].content)["thinking"], {"type": "disabled"})
        client.close()

    def test_unconfigured_probe_makes_no_network_request(self):
        with patch.object(ui, "active_llm_provider", return_value=None), \
                patch.object(httpx, "AsyncClient") as network:
            with TestClient(ui.app) as client:
                self.assertEqual(client.post("/api/llm-provider/test").status_code, 503)
            network.assert_not_called()

    def test_text_adapter_rejects_unimplemented_protocol(self):
        with self.assertRaises(server.HTTPException) as error:
            text_provider.generate(base_url="https://example.invalid", api_key="test", model="test",
                                   messages=[], protocol="anthropic-messages")
        self.assertEqual(error.exception.status_code, 422)


if __name__ == "__main__":
    unittest.main()
