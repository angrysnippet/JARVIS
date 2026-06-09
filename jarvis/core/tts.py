"""Text-to-Speech (Layer 10 output).

Backends, in preference order:
  PiperTTS  - the spec's choice; runs a local `piper` binary (fast, good voice).
  SapiTTS   - Windows System.Speech via PowerShell. Zero install, works out of
              the box on Windows, so voice output is functional today.
  NullTTS   - prints the text. Last resort on a box with no speech available.

All backends expose: .name, .available(), .speak(text), .speak_to_file(text, path),
and .stop() to interrupt speech that is currently playing.

Interruptible playback: speech is rendered to a WAV first, then played via
winsound in async mode. That lets stop() halt it instantly with PlaySound(None,
SND_PURGE) from any thread -- killing a synth subprocess mid-`Speak()` does NOT
reliably stop Windows audio (it plays the buffered utterance to the end), which
is why we render-then-play instead of speaking directly.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path


def _play_wav(path: Path, stop_event: threading.Event | None = None,
              set_proc=None) -> None:
    """Play a WAV file, blocking until it finishes or stop_event is set.

    On Windows uses winsound async + SND_PURGE so playback can be cut off from
    another thread. Elsewhere shells out to aplay/afplay/ffplay (killable).
    """
    if os.name == "nt":
        try:
            import wave
            import winsound
            with wave.open(str(path), "rb") as w:
                secs = w.getnframes() / float(w.getframerate() or 1)
            winsound.PlaySound(str(path),
                               winsound.SND_FILENAME | winsound.SND_ASYNC)
            # block for the clip's length; if stop fires first, purge the audio
            if stop_event is not None:
                if stop_event.wait(timeout=secs + 0.3):
                    winsound.PlaySound(None, winsound.SND_PURGE)
            else:
                time.sleep(secs + 0.3)
            return
        except Exception:
            pass
    for player in ("aplay", "afplay", "ffplay"):
        if shutil.which(player):
            args = [player, str(path)]
            if player == "ffplay":
                args = ["ffplay", "-nodisp", "-autoexit", str(path)]
            proc = subprocess.Popen(
                args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if set_proc:
                set_proc(proc)
            try:
                while proc.poll() is None:
                    if stop_event is not None and stop_event.wait(timeout=0.1):
                        proc.terminate()
                        break
                    if stop_event is None:
                        proc.wait()
                        break
            finally:
                if set_proc:
                    set_proc(None)
            return


class NullTTS:
    name = "null"

    def available(self) -> bool:
        return True

    def speak(self, text: str) -> None:
        print(f"[tts] {text}")

    def speak_to_file(self, text: str, path: str) -> str:
        Path(path).write_text(text, encoding="utf-8")
        return path

    def stop(self) -> None:
        pass


class SapiTTS:
    """Windows SAPI (System.Speech) via PowerShell. No dependencies."""

    name = "sapi"

    def __init__(self, voice: str | None = None, rate: int = 0):
        self.voice = voice          # e.g. "Microsoft Zira Desktop"; None = default
        self.rate = rate            # -10..10
        self._proc: subprocess.Popen | None = None   # the live render process
        self._stop = threading.Event()

    def available(self) -> bool:
        return os.name == "nt" and shutil.which("powershell") is not None

    def _script(self, to_file: str | None) -> str:
        lines = [
            "Add-Type -AssemblyName System.Speech",
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer",
            f"$s.Rate = {int(self.rate)}",
        ]
        if self.voice:
            lines.append(f"try {{ $s.SelectVoice('{self.voice}') }} catch {{}}")
        if to_file:
            safe = to_file.replace("'", "''")
            lines.append(f"$s.SetOutputToWaveFile('{safe}')")
        lines.append("$s.Speak($env:JARVIS_TTS_TEXT)")
        lines.append("$s.Dispose()")
        return "; ".join(lines)

    def _run(self, text: str, to_file: str | None) -> None:
        env = {**os.environ, "JARVIS_TTS_TEXT": text}
        proc = subprocess.Popen(
            ["powershell", "-NoProfile", "-Command", self._script(to_file)],
            env=env,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        self._proc = proc
        try:
            proc.wait()
        finally:
            self._proc = None

    def speak(self, text: str) -> None:
        from .textfmt import speech_text
        text = speech_text(text)          # strip Markdown so it's not read aloud
        if not text.strip():
            return
        self._stop.clear()
        # Render to a temp WAV, then play it interruptibly. (Speaking directly
        # from PowerShell can't be reliably stopped mid-sentence.)
        tmp = Path(tempfile.gettempdir()) / "jarvis_sapi.wav"
        try:
            self._run(text, str(tmp))
        except Exception:
            return
        if self._stop.is_set():
            return
        _play_wav(tmp, stop_event=self._stop,
                  set_proc=lambda p: setattr(self, "_proc", p))

    def speak_to_file(self, text: str, path: str) -> str:
        self._run(text, path)
        return path

    def stop(self) -> None:
        self._stop.set()
        proc = self._proc
        if proc is not None and proc.poll() is None:   # kill an in-flight render
            try:
                proc.terminate()
            except Exception:
                pass
        if os.name == "nt":
            try:
                import winsound
                winsound.PlaySound(None, winsound.SND_PURGE)   # halt playback
            except Exception:
                pass


class PiperTTS:
    """Local Piper binary (spec's preferred voice). Requires `piper` on PATH and
    a voice model (.onnx). Renders to WAV, then plays it."""

    name = "piper"

    def __init__(self, model_path: str | None = None, binary: str = "piper"):
        self.model_path = model_path
        self.binary = binary
        self._proc: subprocess.Popen | None = None   # external player, if used
        self._stop = threading.Event()

    def available(self) -> bool:
        return shutil.which(self.binary) is not None and bool(self.model_path) \
            and Path(self.model_path).exists()

    def speak_to_file(self, text: str, path: str) -> str:
        cmd = [self.binary, "--model", self.model_path, "--output_file", path]
        subprocess.run(cmd, input=text.encode("utf-8"), check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return path

    def speak(self, text: str) -> None:
        from .textfmt import speech_text
        text = speech_text(text)          # strip Markdown so it's not read aloud
        if not text.strip():
            return
        self._stop.clear()
        tmp = Path(tempfile.gettempdir()) / "jarvis_piper.wav"
        self.speak_to_file(text, str(tmp))
        if self._stop.is_set():
            return
        _play_wav(tmp, stop_event=self._stop,
                  set_proc=lambda p: setattr(self, "_proc", p))

    def stop(self) -> None:
        self._stop.set()
        proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass
        if os.name == "nt":
            try:
                import winsound
                winsound.PlaySound(None, winsound.SND_PURGE)   # halt async playback
            except Exception:
                pass


def get_tts(config=None) -> NullTTS | SapiTTS | PiperTTS:
    """Pick the best available backend, honouring config when set."""
    backend = "auto"
    voice = None
    model_path = None
    rate = 0
    if config is not None:
        backend = config.get("voice", "tts", "backend", default="auto")
        voice = config.get("voice", "tts", "voice", default=None)
        model_path = config.get("voice", "tts", "piper_model", default=None)
        rate = config.get("voice", "tts", "rate", default=0)

    piper = PiperTTS(model_path=model_path)
    sapi = SapiTTS(voice=voice, rate=rate)

    if backend == "piper":
        return piper if piper.available() else NullTTS()
    if backend == "sapi":
        return sapi if sapi.available() else NullTTS()
    # auto
    if piper.available():
        return piper
    if sapi.available():
        return sapi
    return NullTTS()
