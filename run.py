"""Cross-platform source launcher; WSL is optional for the Windows avatar engine."""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser

ROOT = Path(__file__).resolve().parent
APP = ROOT / "app"
MODELS = ROOT / "AI-Girlfriend-Models"
sys.path.insert(0, str(APP))
from source_runtime import select_device, pipeline_config


def environment(backend: str) -> dict[str, str]:
    env = os.environ.copy()
    env.update({
        "PYTHONPATH": os.pathsep.join([str(APP), str(APP / "speech-to-speech/src")]),
        "PYTHONNOUSERSITE": "1", "PYTHONIOENCODING": "utf-8",
        "DSH_BACKEND": backend,
        "CYBER_HEYGEM_ENABLED": "1" if env.get("COMPANION_OWNED_AVATAR") == "1" else "0",
        "COMPANION_ROUTING": env.get("COMPANION_ROUTING", "1"),
        "CYBER_LLM_PID": "0", "CYBER_DSH_BRIDGE_URL": "http://127.0.0.1:8790/v1",
        "OMNIVOICE_URL": "http://127.0.0.1:8791", "OMNIVOICE_VOICE": "",
        "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1",
    })
    bypass = env.get("NO_PROXY", "").split(",") + ["127.0.0.1", "localhost", "::1"]
    env["NO_PROXY"] = ",".join(dict.fromkeys(item for item in bypass if item))
    return env


def preflight(voice: bool, backend: str, tts_python: str | None, voice_python: str | None = None) -> list[str]:
    errors = []
    for module in ("fastapi", "httpx", "PIL", "uvicorn", "websockets"):
        if importlib.util.find_spec(module) is None:
            errors.append(f"Missing {module}: run uv sync --locked")
    if backend == "dsh" and importlib.util.find_spec("deepseek_harness") is None:
        errors.append("DSH SDK/runtime is not installed; use native or install DSH separately")
    if voice:
        if voice_python and Path(voice_python).is_file():
            check = subprocess.run([voice_python, '-c', 'import torch,transformers,openai,numpy,nltk,rich,requests,scipy'],
                                   capture_output=True, timeout=90)
            if check.returncode:
                errors.append("Voice environment import check failed; inspect requirements/voice-win-cu130.lock")
        else:
            errors.append("Missing voice interpreter; prepare runtime/voice-env first")
        for item in ("stt/whisper-large-v3-turbo/config.json", "vad/silero-vad/hubconf.py",
                     "tts/omnivoice/model.safetensors"):
            if not (MODELS / item).is_file():
                errors.append(f"Missing model: {MODELS / item}")
        if not tts_python or not Path(tts_python).is_file():
            errors.append("--voice requires --tts-python pointing to an isolated OmniVoice interpreter")
        if not any((APP / 'voices').glob('*/ref_audio.wav')):
            errors.append("No reference voice: upload one or create the synthetic system-test voice")
    return errors


def wait_ready(url: str, child: subprocess.Popen, timeout: int = 60) -> None:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if child.poll() is not None:
            raise RuntimeError(f"Service exited ({child.returncode}): {url}; see app/logs/source-*.log")
        try:
            with opener.open(url, timeout=2) as response:
                payload = json.load(response)
            if payload.get("ok") is False:
                raise RuntimeError(f"Service reports unhealthy: {url}")
            return
        except (OSError, ValueError):
            time.sleep(0.3)
    raise RuntimeError(f"Timed out: {url}; see app/logs/source-*.log")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", choices=("native", "dsh"), default="native")
    parser.add_argument("--check", action="store_true", help="Check dependencies without starting services")
    parser.add_argument("--voice", action="store_true", help="Start optional local speech services (experimental on macOS)")
    parser.add_argument("--tts-python", help="Python executable for the separate OmniVoice environment")
    parser.add_argument("--voice-python", help="Python executable for the speech environment")
    parser.add_argument("--device", choices=("auto", "cuda", "mps", "cpu"), default="auto")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--stop", action="store_true", help="Ask the source launcher to stop its owned services")
    args = parser.parse_args()
    stop_file = ROOT / "runtime/source-stop.request"
    process_file = ROOT / "runtime/source-launcher.json"
    if args.stop:
        if not process_file.exists():
            print("No source launcher registry found; no process was stopped.")
            return 1
        stop_file.write_text("stop", encoding="ascii")
        print("Stop requested; only services owned by this launcher will be stopped.")
        return 0
    suffix = "Scripts/python.exe" if os.name == "nt" else "bin/python"
    if args.voice:
        args.voice_python = str(Path(args.voice_python).resolve()) if args.voice_python else str(ROOT / "runtime/voice-env" / suffix)
        args.tts_python = str(Path(args.tts_python).resolve()) if args.tts_python else str(ROOT / "runtime/tts-env" / suffix)
    errors = preflight(args.voice, args.backend, args.tts_python, args.voice_python)
    print(f"Platform: {sys.platform}; Python: {sys.version.split()[0]}; Backend: {args.backend}")
    if errors:
        print("\n".join("ERROR: " + error for error in errors))
        return 1
    if args.check:
        print("Selected profile dependencies are present. Model inference / upstream access not tested.")
        return 0
    ports = [8790, 7860] + ([8791, 8766] if args.voice else [])
    # Refuse to reuse or terminate unknown processes on either OS.
    for port in ports:
        with socket.socket() as sock:
            if sock.connect_ex(("127.0.0.1", port)) == 0:
                print(f"ERROR: Port {port} is occupied; no process was stopped.")
                return 1
    env = environment(args.backend)
    # UI retains avatar process ownership; this also works with an already
    # running older desktop controller, without adopting/killing that controller.
    env['CYBER_AVATAR_MANAGED']='1'
    env['CYBER_HEYGEM_ENABLED']='1'
    if args.voice:
        ffmpeg = subprocess.run([args.voice_python, "-c", "import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())"],
                                check=True, capture_output=True, text=True).stdout.strip()
        env["AI_GIRLFRIEND_FFMPEG"] = ffmpeg
        env["PATH"] = str(Path(ffmpeg).parent) + os.pathsep + env.get("PATH", "")
    logs = APP / "logs"
    logs.mkdir(exist_ok=True)
    process_file.parent.mkdir(exist_ok=True)
    stop_file.unlink(missing_ok=True)
    process_file.write_text(json.dumps({"pid": os.getpid(), "root": str(ROOT), "voice": args.voice}), encoding="utf-8")
    children = []
    streams = []

    def start(label, command, cwd=APP, custom_env=None):
        stream = (logs / f"source-{label}.log").open("ab")
        streams.append(stream)
        child = subprocess.Popen(command, cwd=cwd, env=custom_env or env, stdout=stream,
                                 stderr=subprocess.STDOUT,
                                 creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        children.append(child)
        return child

    try:
        bridge = start("bridge", [args.voice_python if args.voice else sys.executable, str(APP / "dsh-bridge/server.py")])
        wait_ready("http://127.0.0.1:8790/health", bridge)
        ui = start("ui", [sys.executable, "-m", "uvicorn", "ui.server:app", "--host", "127.0.0.1", "--port", "7860"])
        wait_ready("http://127.0.0.1:7860/health", ui)
        if args.voice:
            device = subprocess.run([args.voice_python, "-c",
                "import sys; from source_runtime import select_device; print(select_device(sys.argv[1]))", args.device],
                check=True, capture_output=True, text=True, env=env).stdout.strip()
            tts_env = dict(env, OMNIVOICE_DEVICE=device)
            tts = start("tts", [args.tts_python, str(APP / "omnivoice/server.py"), "--preload"], custom_env=tts_env)
            wait_ready("http://127.0.0.1:8791/health", tts, timeout=180)
            config = pipeline_config(ROOT, device)
            generated = APP / "heygem-data/runtime/source-pipeline.json"
            generated.parent.mkdir(parents=True, exist_ok=True)
            generated.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
            realtime = start("speech", [args.voice_python, "-m", "speech_to_speech.s2s_pipeline", str(generated)])
            wait_ready("http://127.0.0.1:8766/v1/pool", realtime, timeout=180)
        url = "http://127.0.0.1:7860/" if args.voice else "http://127.0.0.1:7860/text.html"
        print(f"Ready: {url}\nConfigure models in Settings on the main page. Ctrl+C stops owned services.", flush=True)
        if not args.no_browser:
            webbrowser.open(url)
        while True:
            if stop_file.exists():
                break
            if any(child.poll() is not None for child in children):
                raise RuntimeError("A service exited; see app/logs/source-*.log")
            time.sleep(0.5)
    except KeyboardInterrupt:
        return 0
    except Exception as exc:
        print(f"ERROR: {exc}")
        return 1
    finally:
        for child in reversed(children):
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
        for stream in streams:
            stream.close()
        stop_file.unlink(missing_ok=True)
        process_file.unlink(missing_ok=True)


if __name__ == "__main__":
    raise SystemExit(main())
