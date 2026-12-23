"""Small, testable platform boundary shared by source-deployment services."""
from __future__ import annotations

import json
from pathlib import Path


def select_device(requested="auto", torch_module=None):
    if torch_module is None:
        import torch as torch_module
    cuda = torch_module.cuda.is_available()
    mps_backend = getattr(torch_module.backends, "mps", None)
    mps = mps_backend is not None and mps_backend.is_available()
    available = {"cuda": cuda, "mps": mps, "cpu": True}
    if requested == "auto":
        return "cuda" if cuda else "mps" if mps else "cpu"
    if requested not in available or not available[requested]:
        raise ValueError(f"Requested device is unavailable: {requested}")
    return requested


def pipeline_config(root: Path, device: str):
    config = json.loads((root / "app/config/pipeline-realtime.json").read_text(encoding="utf-8"))
    characters = json.loads((root / "app/config/characters.json").read_text(encoding="utf-8"))
    config.update({
        "stt_device": device,
        "stt_torch_dtype": "float16" if device == "cuda" else "float32",
        "vad_model_repo": str(root / "AI-Girlfriend-Models/vad/silero-vad"),
        "stt_model_name": str(root / "AI-Girlfriend-Models/stt/whisper-large-v3-turbo"),
        "responses_api_api_key": "local-gateway",
        "responses_api_base_url": "http://127.0.0.1:7860/api/llm/v1",
        "init_chat_prompt": characters["xiaoman"]["system_prompt"],
        # Faster endpoint detection in hands-free mode, preserving short replies.
        "min_silence_ms": 1000,
        "stt_gen_max_new_tokens": 256,
    })
    # Project-local, bounded tuning; never rewrite the original upstream profile.
    tuning_path = root / 'app/config/speech-tuning.local.json'
    if tuning_path.exists():
        tuning = json.loads(tuning_path.read_text(encoding='utf-8'))
        allowed = {'min_silence_ms': (700,2000), 'min_speech_ms': (100,500),
                   'thresh': (.2,.7), 'stt_gen_num_beams': (1,5), 'stt_gen_max_new_tokens': (128,448)}
        if not isinstance(tuning,dict) or set(tuning)-set(allowed)-{'stt_initial_prompt'}:
            raise ValueError('Unknown speech tuning field')
        for key,value in tuning.items():
            if key == 'stt_initial_prompt':
                if not isinstance(value,str) or len(value)>200:
                    raise ValueError('Expected short ASR vocabulary prompt')
                continue
            low,high=allowed[key]
            if isinstance(value,bool) or not isinstance(value,(int,float)) or not low<=value<=high:
                raise ValueError('Invalid speech tuning value: '+key)
            if key!='thresh' and not isinstance(value,int):
                raise ValueError('Expected integer speech tuning value: '+key)
        config.update(tuning)
    return config
