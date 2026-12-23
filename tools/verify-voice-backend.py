"""Opt-in real STT -> paid LLM -> TTS -> STT check, isolated from user memory."""
from __future__ import annotations

import io
import json
from pathlib import Path
import sys
import tempfile
import time

import httpx
import numpy as np
import soundfile as sf
import torch
from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "app"), str(ROOT / "app/dsh-bridge")]
from native_backend import complete
from long_term_memory import LocalEmbeddings


def main():
    if not torch.cuda.is_available():
        raise RuntimeError("CUDA is unavailable for the Windows acceptance profile")
    print(json.dumps({"torch": torch.__version__, "gpu": torch.cuda.get_device_name(0)}), flush=True)
    models = ROOT / "AI-Girlfriend-Models"
    started = time.monotonic()
    processor = AutoProcessor.from_pretrained(models / "stt/whisper-large-v3-turbo", local_files_only=True)
    stt = AutoModelForSpeechSeq2Seq.from_pretrained(models / "stt/whisper-large-v3-turbo",
             torch_dtype=torch.float16, local_files_only=True).to("cuda")

    def transcribe(audio):
        inputs = processor(audio, sampling_rate=16000, return_tensors="pt").input_features.to("cuda", dtype=torch.float16)
        with torch.inference_mode():
            tokens = stt.generate(inputs, language="zh", task="transcribe", max_new_tokens=128)
        return processor.batch_decode(tokens, skip_special_tokens=True)[0].strip()

    audio, sr = sf.read(ROOT / "app/voices/system-test/ref_audio.wav", dtype="float32")
    if sr != 16000:
        raise RuntimeError("Reference sample rate must be 16000")
    transcript = transcribe(audio)
    if "语音" not in transcript:
        raise RuntimeError("Reference STT did not recover the synthetic test phrase")
    print(json.dumps({"check": "reference_stt", "elapsedMs": round((time.monotonic()-started)*1000),
                      "text": transcript}, ensure_ascii=False), flush=True)
    cfg = json.loads((ROOT / "app/heygem-data/llm-provider.json").read_text(encoding="utf-8"))
    provider = next(p for p in cfg["providers"] if p["id"] == cfg["active"])
    with tempfile.TemporaryDirectory(prefix="voice-acceptance-") as directory:
        _, answer = complete(path=Path(directory) / "conversation.json", base_url=provider["base_url"],
            api_key=provider.get("api_key", ""), auth_mode=provider.get("auth_mode", "api_key"),
            model=provider["model"], persona="你是验收助手，请只用一句简短中文回复，不要使用Markdown。",
            prompt="下面是合成测试语音的识别结果：" + transcript + "。请只回复：语音测试正常。",
            max_tokens=160)
    print(json.dumps({"check": "real_llm", "text": answer}, ensure_ascii=False), flush=True)
    with httpx.Client(timeout=240, trust_env=False) as client:
        deadline = time.monotonic() + 240
        while True:
            try:
                health = client.get("http://127.0.0.1:8791/health", timeout=2)
                if health.status_code == 200 and health.json().get("loaded"):
                    break
            except httpx.HTTPError:
                pass
            if time.monotonic() > deadline:
                raise RuntimeError("TTS service did not become ready")
            time.sleep(1)
        response = client.post("http://127.0.0.1:8791/tts", json={"text": answer, "voice": "system-test"})
    if response.status_code != 200:
        raise RuntimeError(f"TTS HTTP {response.status_code}")
    output = ROOT / "app/output/audio/voice-acceptance.wav"
    output.parent.mkdir(parents=True, exist_ok=True)
    generated, sr = sf.read(io.BytesIO(response.content), dtype="float32")
    if sr != 16000 or generated.size < 1600 or not np.isfinite(generated).all():
        raise RuntimeError("Invalid TTS waveform")
    output.write_bytes(response.content)
    back = transcribe(generated)
    if "测试" not in back:
        raise RuntimeError("Generated speech did not pass round-trip transcription")
    print(json.dumps({"check": "tts_roundtrip", "seconds": round(len(generated)/sr, 2),
                      "text": back, "audio": str(output)}, ensure_ascii=False), flush=True)
    embeddings = LocalEmbeddings(models / "memory/multilingual-e5-small")
    vectors = embeddings.encode(["这是一段语音测试", "我在测试语音系统"])
    if vectors.shape != (2, 384) or not np.isfinite(vectors).all():
        raise RuntimeError("Embedding inference failed")
    print(json.dumps({"ok": True, "embeddingDimensions": 384, "productionMemoryModified": False}), flush=True)


if __name__ == "__main__":
    main()
