"""Audio capture + Voice Activity Detection (Layer 1).

sounddevice is imported lazily so the package works on machines without audio
libraries. VAD defaults to a dependency-free energy gate; Silero-VAD plugs in
when installed (the spec's choice) for better robustness.
"""
from __future__ import annotations

import shutil
from dataclasses import dataclass

import numpy as np


@dataclass
class AudioConfig:
    sample_rate: int = 16000
    channels: int = 1
    frame_ms: int = 30                  # frame granularity for capture/VAD
    silence_ms: int = 2000              # trailing silence that ends an utterance
    min_utterance_s: float = 2.5        # never stop before this — lets you start a sentence
    max_utterance_s: float = 30.0

    @property
    def frame_samples(self) -> int:
        return int(self.sample_rate * self.frame_ms / 1000)


class EnergyVAD:
    """Simple RMS-energy speech gate. No dependencies."""

    name = "energy"

    def __init__(self, threshold: float = 0.0035):
        self.threshold = threshold

    def is_speech(self, frame: np.ndarray) -> bool:
        if frame.dtype == np.int16:
            frame = frame.astype(np.float32) / 32768.0
        rms = float(np.sqrt(np.mean(np.square(frame)))) if frame.size else 0.0
        return rms >= self.threshold


def sounddevice_available() -> bool:
    try:
        import sounddevice  # noqa: F401
        return True
    except Exception:
        return False


class Microphone:
    """Streams 16 kHz mono int16 frames from the default input device."""

    def __init__(self, config: AudioConfig | None = None):
        self.config = config or AudioConfig()
        self._sd = None

    def _ensure(self):
        if self._sd is None:
            try:
                import sounddevice as sd
            except Exception as e:
                raise RuntimeError(
                    "sounddevice is not installed. Install voice extras: "
                    "pip install -r requirements-voice.txt"
                ) from e
            self._sd = sd
        return self._sd

    def frames(self, blocksize: int | None = None):
        """Yield int16 frames until the consumer stops. ``blocksize`` overrides
        the default frame length (wake word wants 1280-sample / 80 ms chunks)."""
        sd = self._ensure()
        cfg = self.config
        n = blocksize or cfg.frame_samples
        with sd.InputStream(samplerate=cfg.sample_rate, channels=cfg.channels,
                            dtype="int16", blocksize=n) as stream:
            while True:
                data, _ = stream.read(n)
                yield data.reshape(-1)

    def record_fixed(self, seconds: float = 5.0) -> np.ndarray:
        """Record exactly ``seconds`` of audio via sd.rec (the reliable path).
        Deterministic, no VAD — best for low-gain mics."""
        sd = self._ensure()
        cfg = self.config
        n = int(seconds * cfg.sample_rate)
        rec = sd.rec(n, samplerate=cfg.sample_rate, channels=cfg.channels,
                     dtype="int16")
        sd.wait()
        return np.asarray(rec).reshape(-1)

    # Speech must exceed the tracked noise floor by this factor to count as
    # speech. The single most important knob for "stops when I stop talking":
    # a fixed threshold can't tell a noisy room from speech; a relative one can.
    VAD_MARGIN = 3.0

    @staticmethod
    def _rms(frame: np.ndarray) -> float:
        if frame.dtype == np.int16:
            frame = frame.astype(np.float32) / 32768.0
        return float(np.sqrt(np.mean(np.square(frame)))) if frame.size else 0.0

    def record_until_silence(self, vad: EnergyVAD | None = None) -> np.ndarray:
        """Record until `silence_ms` of trailing silence (or max length).

        The speech gate AUTO-CALIBRATES to the room: it tracks the running noise
        floor (the quietest recent energy) and treats a frame as speech only when
        it rises well above that floor. This is what makes Jarvis stop promptly
        after you finish — a fixed threshold (the old behaviour) mistook a noisy
        mic/room for endless speech and recorded until the 30s cap.
        """
        import queue
        import time as _time

        sd = self._ensure()
        cfg = self.config
        # The configured threshold is now just an ABSOLUTE floor (a hard minimum
        # so a dead-silent mic can't drive the relative threshold to ~0).
        abs_floor = (vad.threshold if vad is not None else 0.004)
        q: "queue.Queue" = queue.Queue()

        def cb(indata, frames, time_info, status):
            q.put(indata.copy().reshape(-1))

        collected: list[np.ndarray] = []
        silent_ms = 0
        spoken_ms = 0
        spoken = False
        noise_floor: float | None = None
        start = _time.time()
        with sd.InputStream(samplerate=cfg.sample_rate, channels=cfg.channels,
                            dtype="int16", blocksize=cfg.frame_samples,
                            callback=cb):
            while _time.time() - start < cfg.max_utterance_s:
                try:
                    frame = q.get(timeout=0.5)
                except queue.Empty:
                    continue
                collected.append(frame)
                rms = self._rms(frame)

                # Track the noise floor: follow the quietest energy seen, with a
                # slow upward leak so it adapts if the room gets louder. Self-
                # calibrating, so it never assumes the first frames are silence.
                if noise_floor is None:
                    noise_floor = max(rms, 1e-4)
                else:
                    noise_floor = min(noise_floor, rms)   # follow the quietest
                    noise_floor *= 1.0008                  # slow upward leak/frame

                threshold = max(noise_floor * self.VAD_MARGIN, abs_floor)
                if rms >= threshold:
                    spoken = True
                    spoken_ms += cfg.frame_ms
                    silent_ms = 0
                elif spoken:
                    silent_ms += cfg.frame_ms

                # End on trailing silence, but only after a brief minimum window
                # and once we've actually heard speech — so it can't clip the
                # start of your sentence.
                elapsed = _time.time() - start
                if (silent_ms >= cfg.silence_ms and elapsed >= cfg.min_utterance_s
                        and spoken_ms >= 300):
                    break
        if not collected:
            return np.zeros(0, dtype=np.int16)
        return np.concatenate(collected)
