"""Speech-to-Text (Layer 3) — faster-whisper wrapper.

faster-whisper is imported lazily. Whisper-small by default for latency (the
spec's tradeoff). Returns a structured TranscriptionResult passed on to the
Mode Router.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class TranscriptionResult:
    text: str
    confidence: float
    language: str
    duration_s: float


def faster_whisper_available() -> bool:
    try:
        import faster_whisper  # noqa: F401
        return True
    except Exception:
        return False


class STT:
    def __init__(self, model_size: str = "small", device: str = "cpu",
                 compute_type: str = "int8", language: str = "en",
                 auto_gain: bool = True, max_gain: float = 20.0):
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type
        self.language = language
        self.auto_gain = auto_gain      # amplify quiet mics before transcribing
        self.max_gain = max_gain
        self._model = None

    def _normalize(self, audio: np.ndarray) -> np.ndarray:
        """Peak-normalize quiet audio so whisper can hear low-gain mics, capped
        to avoid blowing up background noise."""
        peak = float(np.max(np.abs(audio))) if audio.size else 0.0
        if peak < 0.002:           # essentially silence; leave it alone
            return audio
        gain = min(0.4 / peak, self.max_gain)
        if gain > 1.0:
            audio = np.clip(audio * gain, -1.0, 1.0)
        return audio

    def _ensure(self):
        if self._model is None:
            try:
                from faster_whisper import WhisperModel
            except Exception as e:
                raise RuntimeError(
                    "faster-whisper is not installed. Install voice extras: "
                    "pip install -r requirements-voice.txt"
                ) from e
            self._model = WhisperModel(self.model_size, device=self.device,
                                       compute_type=self.compute_type)
        return self._model

    def transcribe(self, audio: np.ndarray) -> TranscriptionResult:
        model = self._ensure()
        if audio.dtype == np.int16:
            audio = audio.astype(np.float32) / 32768.0
        if self.auto_gain:
            audio = self._normalize(audio)
        segments, info = model.transcribe(audio, language=self.language,
                                          beam_size=5)
        texts, logprobs = [], []
        for seg in segments:
            texts.append(seg.text)
            logprobs.append(getattr(seg, "avg_logprob", 0.0))
        text = " ".join(t.strip() for t in texts).strip()
        # Map average log-prob to a rough 0-1 confidence.
        conf = float(np.exp(np.mean(logprobs))) if logprobs else 0.0
        return TranscriptionResult(
            text=text,
            confidence=round(min(max(conf, 0.0), 1.0), 3),
            language=getattr(info, "language", self.language),
            duration_s=round(getattr(info, "duration", len(audio) / 16000.0), 2),
        )
