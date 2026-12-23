"""Download pinned public voice/memory assets; no LLM or unverified rootfs."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import time

from huggingface_hub import snapshot_download

ROOT = Path(__file__).resolve().parents[1]
MODELS = ROOT / "AI-Girlfriend-Models"
ASSETS = [
    ("k2-fsa/OmniVoice", "c5fdb5ccb189668d56333f77ba2629f4cd7535f4", "tts/omnivoice",
     ["*.json", "*.safetensors", "*.txt", "*.model", "*.tiktoken", "LICENSE*", "README*"]),
    ("openai/whisper-large-v3-turbo", "41f01f3fe87f28c78e2fbf8b568835947dd65ed9", "stt/whisper-large-v3-turbo",
     ["*.json", "*.safetensors", "*.txt", "*.model", "LICENSE*", "README*"]),
    ("intfloat/multilingual-e5-small", "614241f622f53c4eeff9890bdc4f31cfecc418b3", "memory/multilingual-e5-small",
     ["config.json", "model.safetensors", "sentencepiece.bpe.model", "special_tokens_map.json",
      "tokenizer_config.json", "tokenizer.json", "README.md", "LICENSE*"]),
]


def main():
    MODELS.mkdir(exist_ok=True)
    manifest = {"assets": [], "digitalHuman": {"status": "not_downloaded",
        "reason": "Matching WSL rootfs has no verified download URL in the source repository"}}
    for repo, revision, relative, patterns in ASSETS:
        target = MODELS / relative
        print(f"Downloading {repo} @ {revision} -> {target}", flush=True)
        for attempt in range(3):
            try:
                snapshot_download(repo_id=repo, revision=revision, local_dir=target,
                                  allow_patterns=patterns, max_workers=3)
                break
            except Exception as exc:
                print(f"Download attempt {attempt + 1} failed: {type(exc).__name__}", flush=True)
                if attempt == 2:
                    raise
                time.sleep(5 * (attempt + 1))
        manifest["assets"].append({"repo": repo, "revision": revision, "path": relative,
            "bytes": sum(p.stat().st_size for p in target.rglob("*") if p.is_file() and ".cache" not in p.parts)})
        (MODELS / "download-manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        print(f"Completed: {repo}", flush=True)
    vad = MODELS / "vad/silero-vad"
    vad.parent.mkdir(exist_ok=True)
    if not (vad / "hubconf.py").exists():
        if vad.exists():
            raise RuntimeError("Incomplete VAD directory exists; inspect it before retrying")
        subprocess.run(["git", "clone", "--depth", "1", "--branch", "v6.2.1",
                        "https://github.com/snakers4/silero-vad.git", str(vad)], check=True)
    revision = subprocess.check_output(["git", "-C", str(vad), "rev-parse", "HEAD"], text=True).strip()
    manifest["assets"].append({"repo": "snakers4/silero-vad", "tag": "v6.2.1", "revision": revision,
                               "path": "vad/silero-vad"})
    (MODELS / "download-manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print("Voice and memory downloads complete; digital-human rootfs is NOT included.", flush=True)


if __name__ == "__main__":
    main()
