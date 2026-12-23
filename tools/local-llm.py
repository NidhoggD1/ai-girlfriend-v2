"""Project-local Ollama launcher and explicit model preparation (Windows/macOS).

Install Ollama separately; Windows also accepts the official portable distribution
under runtime/ollama. Never changes system environment variables or API keys.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import time

import httpx

ROOT = Path(__file__).resolve().parents[1]
API = "http://127.0.0.1:11434"
MODELS = ("qwen3.5:2b", "qwen3.5:4b", "qwen3.5:9b")


def environment():
    return dict(os.environ, OLLAMA_HOST="127.0.0.1:11434",
                OLLAMA_MODELS=str(ROOT / "AI-Girlfriend-Models/llm/ollama"),
                OLLAMA_CONTEXT_LENGTH="8192", OLLAMA_NUM_PARALLEL="1",
                OLLAMA_MAX_LOADED_MODELS="1", OLLAMA_KEEP_ALIVE="5m")


def serve():
    with socket.socket() as sock:
        if sock.connect_ex(("127.0.0.1", 11434)) == 0:
            raise RuntimeError("Port 11434 is occupied; no existing service was changed.")
    portable = ROOT / "runtime/ollama/ollama.exe"
    executable = str(portable) if portable.is_file() else shutil.which("ollama")
    if not executable:
        raise RuntimeError("Install official Ollama first: https://ollama.com/download")
    child = subprocess.Popen([executable, "serve"], env=environment(), cwd=ROOT)
    try:
        return child.wait()
    finally:
        if child.poll() is None:
            child.terminate()
            child.wait(timeout=15)


def prepare(model, activate=False):
    # Only downloads the explicitly selected model. Does not switch providers on failure.
    with httpx.Client(trust_env=False, timeout=httpx.Timeout(180, connect=10)) as client:
        client.get(API + "/api/version").raise_for_status()
        last = 0
        with client.stream("POST", API + "/api/pull", json={"model": model, "stream": True}) as response:
            response.raise_for_status()
            for line in response.iter_lines():
                if not line:
                    continue
                event = json.loads(line)
                if event.get("error"):
                    raise RuntimeError(event["error"])
                if time.monotonic() - last > 10 or event.get("status") == "success":
                    print(json.dumps(event, ensure_ascii=True), flush=True)
                    last = time.monotonic()
        started = time.monotonic()
        response = client.post(API + "/api/chat", json={
            "model": model, "stream": False, "think": False,
            "messages": [{"role": "user", "content": "请只回复：本地模型正常"}],
            "options": {"num_ctx": 8192, "num_predict": 80},
        })
        response.raise_for_status()
        answer = response.json().get("message", {}).get("content", "").strip()
        if not answer:
            raise RuntimeError("Model returned no answer; provider was not changed.")
        print("Local inference:", answer, "seconds:", round(time.monotonic() - started, 2), flush=True)
        # Verify the same Chat Completions boundary the framework actually uses.
        response = client.post(API + "/v1/chat/completions", json={
            "model": model, "stream": False, "reasoning_effort": "none", "max_tokens": 80,
            "messages": [{"role": "user", "content": "请只回复：兼容接口正常"}],
        })
        response.raise_for_status()
        if not response.json()["choices"][0]["message"]["content"].strip():
            raise RuntimeError("Chat Completions returned no answer; provider was not changed.")
        metadata = client.post(API + "/api/show", json={"model": model})
        metadata.raise_for_status()
        manifest = {"model": model, "details": metadata.json().get("details"),
                    "context": 8192, "thinking": False, "openai_compatible_probe": True,
                    "activated": False}
        if activate:
            response = client.put("http://127.0.0.1:7860/api/llm-provider", json={
                "action": "upsert", "id": "local-" + model.replace(":", "-"),
                "label": "Local " + model, "baseUrl": API + "/v1", "model": model,
                "custom": True, "authRequired": False, "activate": True,
            })
            response.raise_for_status()
            manifest["activated"] = True
            print("Local provider activated; existing providers and keys retained.", flush=True)
        path = ROOT / "runtime/local-llm-manifest.json"
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("serve", "prepare"))
    parser.add_argument("--model", choices=MODELS, default="qwen3.5:9b")
    parser.add_argument("--activate", action="store_true", help="Activate only after two successful probes; retain other providers")
    args = parser.parse_args()
    if args.action == "serve":
        return serve()
    prepare(args.model, args.activate)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
