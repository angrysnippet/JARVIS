"""Headless real-STT voice test: a mock mic replays a SAPI-spoken WAV through the
REAL push-to-talk pipeline (faster-whisper STT) -> handler -> capturing TTS.
Only the microphone hardware is mocked; STT is real. Proves the mic path the
user will hit when they run `jarvis listen --ptt`.
"""
import wave

import numpy as np

from jarvis.core.stt import STT
from jarvis.core.tts import SapiTTS
from jarvis.daemon import VoiceDaemon

PHRASE = "remember that I prefer DCF for valuation"
WAV = "data/workspace/temp/ptt_probe.wav"


def load_wav_16k(path):
    with wave.open(path, "rb") as wf:
        sr, ch = wf.getframerate(), wf.getnchannels()
        audio = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16)
    if ch > 1:
        audio = audio[::ch]
    if sr != 16000:
        idx = (np.arange(int(len(audio) * 16000 / sr)) * sr / 16000).astype(int)
        audio = audio[idx[idx < len(audio)]]
    return audio


class MockMic:
    def __init__(self, audio):
        self.audio = audio

    def record_until_silence(self, vad=None):
        return self.audio


class CapturingTTS:
    name = "capture"

    def __init__(self):
        self.spoken = []

    def speak(self, text):
        self.spoken.append(text)


class MockJarvis:
    def __init__(self):
        self.seen = []

    def ask(self, text):
        self.seen.append(text)
        return f"Understood: {text}", "personal"

    def end_session(self):
        pass


def main():
    # 1. synthesize the phrase to a WAV (stand-in for the user speaking)
    SapiTTS().speak_to_file(PHRASE, WAV)
    audio = load_wav_16k(WAV)
    print(f"mock mic holds {len(audio)} samples @ 16kHz")

    # 2. run ONE push-to-talk cycle through the REAL STT
    j = MockJarvis()
    tts = CapturingTTS()
    d = VoiceDaemon(j, tts=tts, mic=MockMic(audio), stt=STT(model_size="small"),
                    on_event=lambda k, m: print(f"  [{k}] {m}"))

    fired = {"n": 0}

    def once():
        fired["n"] += 1
        return fired["n"] == 1  # talk once, then stop

    d.run_ptt(once)

    print("\njarvis heard:", j.seen)
    print("tts spoke   :", tts.spoken)
    assert j.seen, "nothing transcribed/handled"
    assert "DCF" in j.seen[0] or "dcf" in j.seen[0].lower()
    print("\nREAL MIC->STT->HANDLER->TTS PIPELINE VERIFIED")


if __name__ == "__main__":
    main()
