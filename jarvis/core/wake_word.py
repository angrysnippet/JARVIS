"""Wake word detection (Layer 2) — openWakeWord wrapper.

openWakeWord is imported lazily. Every frame yields a confidence score; the
trigger fires when confidence exceeds the threshold for a couple of consecutive
frames (per the spec). Custom wake words ("Hey Jarvis") are supported by passing
a trained model path.
"""
from __future__ import annotations

import numpy as np


def openwakeword_available() -> bool:
    try:
        import openwakeword  # noqa: F401
        return True
    except Exception:
        return False


class WakeWordDetector:
    def __init__(self, model: str = "hey_jarvis", threshold: float = 0.6,
                 trigger_frames: int = 2):
        self.model_name = model
        self.threshold = threshold
        self.trigger_frames = trigger_frames
        self._model = None
        self._hot = 0

    def _ensure(self):
        if self._model is None:
            try:
                from openwakeword.model import Model
                import openwakeword.utils as oww_utils
            except Exception as e:
                raise RuntimeError(
                    "openwakeword is not installed. Install voice extras: "
                    "pip install -r requirements-voice.txt"
                ) from e
            # Download the bundled feature extractors + pretrained words (idempotent).
            try:
                oww_utils.download_models()
            except Exception:
                pass
            # onnxruntime ships with faster-whisper; prefer it over tflite.
            self._model = Model(wakeword_models=[self.model_name],
                                inference_framework="onnx")
        return self._model

    def score(self, frame: np.ndarray) -> float:
        model = self._ensure()
        if frame.dtype != np.int16:
            frame = (np.clip(frame, -1, 1) * 32767).astype(np.int16)
        preds = model.predict(frame)
        return max(preds.values()) if preds else 0.0

    def fired(self, frame: np.ndarray) -> bool:
        """Feed one frame; return True when the wake word has fired."""
        if self.score(frame) >= self.threshold:
            self._hot += 1
        else:
            self._hot = 0
        if self._hot >= self.trigger_frames:
            self._hot = 0
            return True
        return False

    def wait(self, mic) -> None:
        """Block, consuming mic frames, until the wake word fires.

        openWakeWord expects ~80 ms (1280-sample) chunks at 16 kHz."""
        for frame in mic.frames(blocksize=1280):
            if self.fired(frame):
                return
