from __future__ import annotations

import logging
from copy import copy
from time import perf_counter
from typing import Any, Iterator, Optional

import numpy as np
import torch
from rich.console import Console
from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor

from speech_to_speech.pipeline.handler_types import STTIn, STTOut
from speech_to_speech.pipeline.messages import Transcription
from speech_to_speech.STT.base_stt_handler import BaseSTTHandler

logger = logging.getLogger(__name__)
console = Console()

SUPPORTED_LANGUAGES = [
    "en",
    "fr",
    "es",
    "zh",
    "ja",
    "ko",
    "hi",
    "de",
    "pt",
    "pl",
    "it",
    "nl",
]


class WhisperSTTHandler(BaseSTTHandler):
    """
    Handles the Speech To Text generation using a Whisper model.
    """

    def setup(
        self,
        model_name: str = "distil-whisper/distil-large-v3",
        device: str = "cuda",
        torch_dtype: str = "float16",
        compile_mode: Optional[str] = None,
        language: Optional[str] = None,
        initial_prompt: str = "",
        gen_kwargs: dict[str, Any] | None = None,
    ) -> None:
        self.device = device
        self.torch_dtype = getattr(torch, torch_dtype)
        self.compile_mode = compile_mode
        self.gen_kwargs = dict(gen_kwargs or {})
        self.start_language = language
        self.last_language = language if language != "auto" else None
        if self.last_language is not None:
            self.gen_kwargs["language"] = self.last_language

        self.processor = AutoProcessor.from_pretrained(model_name)
        if initial_prompt.strip():
            self.gen_kwargs['prompt_ids'] = self.processor.get_prompt_ids(
                initial_prompt.strip(), return_tensors='pt').to(device)
        logger.info('Whisper decoding language=%s beams=%s vocabulary_prompt=%s',
                    language, self.gen_kwargs.get('num_beams',1), bool(initial_prompt.strip()))
        self.model = AutoModelForSpeechSeq2Seq.from_pretrained(
            model_name,
            torch_dtype=self.torch_dtype,
        ).to(device)

        # compile
        if self.compile_mode:
            self.model.generation_config.cache_implementation = "static"
            self.model.forward = torch.compile(self.model.forward, mode=self.compile_mode, fullgraph=True)
        self.model.eval()
        self.warmup()

    def prepare_model_inputs(self, audio: np.ndarray) -> torch.Tensor:
        input_features = self.processor(audio, sampling_rate=16000, return_tensors="pt").input_features
        input_features = input_features.to(self.device, dtype=self.torch_dtype)

        return input_features

    @torch.inference_mode()
    def warmup(self) -> None:
        logger.info(f"Warming up {self.__class__.__name__}")

        # 2 warmup steps for no compile or compile mode with CUDA graphs capture
        n_steps = 1 if self.compile_mode == "default" else 2
        dummy_input = torch.randn(
            (1, self.model.config.num_mel_bins, 3000),
            dtype=self.torch_dtype,
            device=self.device,
        )
        if self.compile_mode not in (None, "default"):
            # generating more tokens than previously will trigger CUDA graphs capture
            # one should warmup with a number of generated tokens above max tokens targeted for subsequent generation
            # hence, having min_new_tokens < max_new_tokens in the future doesn't make sense
            warmup_gen_kwargs = {
                "min_new_tokens": self.gen_kwargs["max_new_tokens"],  # Yes, assign max_new_tokens to min_new_tokens
                "max_new_tokens": self.gen_kwargs["max_new_tokens"],
                **self.gen_kwargs,
            }
        else:
            warmup_gen_kwargs = self.gen_kwargs

        if self.device == "cuda":
            start_event = torch.cuda.Event(enable_timing=True)
            end_event = torch.cuda.Event(enable_timing=True)
            torch.cuda.synchronize()
            start_event.record()

        for _ in range(n_steps):
            _ = self.model.generate(dummy_input, **warmup_gen_kwargs)

        if self.device == "cuda":
            end_event.record()
            torch.cuda.synchronize()

            logger.info(
                f"{self.__class__.__name__}:  warmed up! time: {start_event.elapsed_time(end_event) * 1e-3:.3f} s"
            )

    def process(self, vad_audio: STTIn) -> Iterator[STTOut]:
        logger.debug("infering whisper...")

        started = perf_counter()
        audio = np.asarray(vad_audio.audio, dtype=np.float32)
        valid = audio.size > 0 and np.isfinite(audio).all()
        rms = float(np.sqrt(np.mean(audio.astype(np.float64)**2))) if valid else 0.0
        # Only reject digital silence/invalid input, not short acknowledgements or
        # guessed filler words. Empty final results still close the UI turn.
        if not valid or rms < 1e-5:
            logger.info('speech_timing stage=stt turn=%s skipped=silent_or_invalid', vad_audio.turn_id)
            yield Transcription(text='', language_code=self.last_language, turn_id=vad_audio.turn_id,
                                turn_revision=vad_audio.turn_revision, speech_stopped_at_s=vad_audio.created_at_s)
            return
        input_features = self.prepare_model_inputs(vad_audio.audio)
        with torch.inference_mode():
            pred_ids = self.model.generate(input_features, **self.gen_kwargs)
        if self.start_language not in (None, "auto"):
            language_code = self.last_language or self.start_language
        else:
            language_code = None
            if pred_ids.ndim >= 2 and pred_ids.shape[1] > 1:
                token = self.processor.tokenizer.decode(pred_ids[0, 1])
                if token.startswith("<|") and token.endswith("|>"):
                    language_code = token[2:-2]

            if language_code not in SUPPORTED_LANGUAGES:
                logger.warning("Whisper detected unsupported or missing language token: %s", language_code)
                if self.last_language is not None:
                    gen_kwargs = copy(self.gen_kwargs)
                    gen_kwargs["language"] = self.last_language
                    language_code = self.last_language
                    with torch.inference_mode():
                        pred_ids = self.model.generate(input_features, **gen_kwargs)
            else:
                self.last_language = language_code

        pred_text = self.processor.batch_decode(pred_ids, skip_special_tokens=True, decode_with_timestamps=False)[0]
        # Optional consent session is checked for every segment; no always-on raw recording.
        try:
            from speech_capture import capture_pcm
            capture_pcm((np.clip(audio,-1,1)*32767).astype('<i2').tobytes(), {
                'turn_id':vad_audio.turn_id,'revision':vad_audio.turn_revision,
                'transcript':pred_text,'language':language_code,'rms':rms})
        except Exception:
            logger.warning('Optional local test capture failed; recognition unaffected')
        logger.info('speech_timing stage=stt turn=%s rev=%s audio_ms=%.0f elapsed_ms=%.0f chars=%d rms=%.5f clipped_pct=%.2f',
                    vad_audio.turn_id, vad_audio.turn_revision, len(vad_audio.audio)/16,
                    (perf_counter()-started)*1000, len(pred_text), rms, float(np.mean(np.abs(audio)>=.995))*100)

        logger.debug("finished whisper inference")
        console.print(f"[yellow]USER: {pred_text}")
        logger.debug(f"Language Code Whisper: {language_code}")

        if self.start_language == "auto" and language_code:
            language_code += "-auto"

        yield Transcription(
            text=pred_text,
            language_code=language_code,
            turn_id=vad_audio.turn_id,
            turn_revision=vad_audio.turn_revision,
            speech_stopped_at_s=vad_audio.created_at_s,
        )
