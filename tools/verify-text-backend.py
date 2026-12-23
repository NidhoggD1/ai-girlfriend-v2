"""Opt-in paid integration check using synthetic data and an isolated bridge.

Uses the active provider's saved credentials without printing them. Never
modifies the real conversation, facts, persona, affinity, or provider settings.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import uuid

import httpx

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"
BOOTSTRAP = """
import sys
sys.path.insert(0, sys.argv[1])
import server
import uvicorn
server._cfg = server.load_config()
server._cfg.update(backend='native', native_home=sys.argv[2])
uvicorn.run(server.app, host='127.0.0.1', port=int(sys.argv[3]), log_level='error')
"""


def main():
    config = json.loads((APP / "heygem-data/llm-provider.json").read_text(encoding="utf-8"))
    provider = next(p for p in config["providers"] if p["id"] == config["active"])
    headers = {"X-Upstream-Base-Url": provider["base_url"],
               "X-Upstream-Auth-Mode": provider.get("auth_mode", "api_key"),
               "X-Companion-Output-Mode": "voice-only"}
    if provider.get("api_key"):
        headers["Authorization"] = "Bearer " + provider["api_key"]
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    results = []
    child = None
    with tempfile.TemporaryDirectory(prefix="ai-companion-acceptance-") as directory:
        home = Path(directory)
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONNOUSERSITE="1")

        def start():
            nonlocal child
            child = subprocess.Popen(
                [sys.executable, "-c", BOOTSTRAP, str(APP / "dsh-bridge"), directory, str(port)],
                cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                if child.poll() is not None:
                    raise RuntimeError("Isolated bridge failed to start")
                try:
                    response = client.get(url + "/health", timeout=1)
                    response.raise_for_status()
                    return
                except httpx.HTTPError:
                    time.sleep(0.2)
            raise RuntimeError("Isolated bridge startup timed out")

        def stop():
            if child is not None and child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()

        def chat(label, prompt, stream=False):
            started = time.monotonic()
            response = client.post(url + "/v1/chat/completions", headers=headers, json={
                "model": provider["model"], "stream": stream,
                "messages": [
                    {"role": "system", "content": "你是软件验收助手。只按要求简短回答，保留测试代号的原样拼写。"},
                    {"role": "user", "content": prompt}]})
            if response.status_code != 200:
                raise RuntimeError(f"{label}: bridge returned HTTP {response.status_code}")
            if stream:
                text = ""
                for line in response.text.splitlines():
                    if line.startswith("data: {"):
                        frame = json.loads(line[6:])
                        text += frame["choices"][0].get("delta", {}).get("content", "")
                if "data: [DONE]" not in response.text:
                    raise RuntimeError("SSE end marker missing")
            else:
                text = response.json()["choices"][0]["message"]["content"]
            results.append({"check": label, "elapsedMs": round((time.monotonic() - started) * 1000)})
            print(json.dumps(results[-1]), flush=True)
            return text

        with httpx.Client(timeout=200, trust_env=False) as client:
            try:
                start()
                code = "CHECK-" + uuid.uuid4().hex[:8].upper()
                chat("first_turn", f"这是合成验收测试，不是用户真实资料。本轮测试代号是 {code}。请只回答：已记录。")
                answer = chat("followup", "刚才的测试代号是什么？只回复代号。")
                if code not in answer:
                    raise RuntimeError("Follow-up recall failed")
                session = client.get(url + "/health").json()["session_id"]
                stop()
                start()
                restored = client.get(url + "/health").json()
                if restored["session_id"] != session or restored["memory"]["turns"] != 2:
                    raise RuntimeError("Persisted session was not restored")
                answer = chat("restart_recall_sse", "重启前的测试代号是什么？只回复代号。", stream=True)
                if code not in answer:
                    raise RuntimeError("Restart recall failed")
                history = json.loads((home / "conversation.json").read_text(encoding="utf-8"))
                if len(history["turns"]) != 3:
                    raise RuntimeError("Unexpected completed turn count")
                print(json.dumps({"ok": True, "model": provider["model"], "checks": 3,
                                  "restartRestored": True, "sseCompatible": True,
                                  "productionMemoryModified": False}), flush=True)
            finally:
                stop()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        # Never print raw HTTP bodies, headers, provider settings, or credentials.
        print("Verification failed: " + type(exc).__name__, file=sys.stderr)
        raise SystemExit(1)
