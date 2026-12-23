import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location("local_llm_tool", ROOT / "tools/local-llm.py")
local = importlib.util.module_from_spec(spec)
spec.loader.exec_module(local)
HTTP_CLIENT = httpx.Client


class LocalLlmTests(unittest.TestCase):
    def test_environment_is_project_local_and_limits_residency(self):
        env = local.environment()
        self.assertEqual(env["OLLAMA_HOST"], "127.0.0.1:11434")
        self.assertEqual(env["OLLAMA_NUM_PARALLEL"], "1")
        self.assertEqual(env["OLLAMA_MAX_LOADED_MODELS"], "1")
        self.assertTrue(Path(env["OLLAMA_MODELS"]).is_relative_to(ROOT))

    def prepare(self, *, activate=False, empty=False):
        requests = []
        def transport(request):
            requests.append(request)
            path = request.url.path
            if path == "/api/pull":
                return httpx.Response(200, text='{"status":"success"}\n')
            if path == "/api/chat":
                return httpx.Response(200, json={"message": {"content": "" if empty else "OK"}})
            if path == "/v1/chat/completions":
                return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})
            return httpx.Response(200, json={"ok": True, "details": {"quantization_level": "Q4_K_M"}})
        with tempfile.TemporaryDirectory() as directory, patch.object(local, "ROOT", Path(directory)), \
                patch.object(local.httpx, "Client", side_effect=lambda **kw: HTTP_CLIENT(
                    transport=httpx.MockTransport(transport), **kw)):
            if empty:
                with self.assertRaisesRegex(RuntimeError, "provider was not changed"):
                    local.prepare("qwen3.5:4b", activate)
            else:
                local.prepare("qwen3.5:4b", activate)
                manifest = json.loads((Path(directory) / "runtime/local-llm-manifest.json").read_text())
                self.assertEqual(manifest["activated"], activate)
        return requests

    def test_prepare_does_not_change_provider_by_default(self):
        self.assertFalse(any(r.method == "PUT" for r in self.prepare()))

    def test_activation_uses_upsert_without_sending_or_removing_saved_keys(self):
        calls = self.prepare(activate=True)
        self.assertEqual(calls[-1].method, "PUT")
        self.assertEqual(calls[-1].url.path, "/api/llm-provider")
        payload = json.loads(calls[-1].content)
        self.assertEqual(payload["action"], "upsert")
        self.assertFalse(payload["authRequired"])
        self.assertNotIn("apiKey", payload)

    def test_empty_completion_never_activates(self):
        self.assertFalse(any(r.method == "PUT" for r in self.prepare(activate=True, empty=True)))
