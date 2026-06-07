"""Phase 5 voice smoke test — drives the daemon pipeline with MOCK components
(mock mic frames, mock wake word, mock STT, mock Jarvis, capturing TTS), so the
full wake -> record -> STT -> ask -> TTS wiring is verified without audio
hardware or an API key.
"""
import numpy as np

from jarvis.daemon import VoiceDaemon


# --- mocks ---
class MockJarvis:
    def __init__(self):
        self.seen = []

    def ask(self, text):
        self.seen.append(text)
        return f"You said {text}. Recommendation: GO.", "personal"

    def end_session(self):
        pass


class CapturingTTS:
    name = "capture"

    def __init__(self):
        self.spoken = []

    def speak(self, text):
        self.spoken.append(text)


class MockMic:
    def frames(self):
        # 5 frames of silence; the mock wake word fires regardless.
        for _ in range(5):
            yield np.zeros(480, dtype=np.int16)

    def record_until_silence(self, vad=None):
        return np.zeros(8000, dtype=np.int16)


class MockWake:
    def __init__(self):
        self.calls = 0

    def wait(self, mic):
        self.calls += 1
        if self.calls > 1:        # fire once, then stop the loop
            raise KeyboardInterrupt
        return


class MockSTT:
    def transcribe(self, audio):
        from jarvis.core.stt import TranscriptionResult
        return TranscriptionResult(text="screen barium sulphate opportunity",
                                   confidence=0.94, language="en", duration_s=2.3)


def main():
    j = MockJarvis()
    tts = CapturingTTS()

    # 1) text-simulation path
    print("--- text-sim mode ---")
    d = VoiceDaemon(j, tts=tts, on_event=lambda k, m: print(f"  [{k}] {m}"))
    d.run_text(["what is WACC", "screen sodium hexametaphosphate opportunity", "exit"])
    print("jarvis saw:", j.seen)
    print("tts spoke :", tts.spoken)

    # 2) full voice loop with mock mic/wake/stt
    print("\n--- voice loop (mock hardware) ---")
    j2 = MockJarvis()
    tts2 = CapturingTTS()
    d2 = VoiceDaemon(j2, tts=tts2, mic=MockMic(), wake=MockWake(), stt=MockSTT(),
                     on_event=lambda k, m: print(f"  [{k}] {m}"))
    try:
        d2.run()
    except KeyboardInterrupt:
        print("  (loop stopped)")
    print("jarvis saw:", j2.seen)
    print("tts spoke :", tts2.spoken)

    assert j.seen == ["what is WACC", "screen sodium hexametaphosphate opportunity"]
    assert tts.spoken and all("Recommendation: GO" in s for s in tts.spoken)
    assert j2.seen == ["screen barium sulphate opportunity"]
    assert tts2.spoken
    print("\nALL VOICE PIPELINE ASSERTIONS PASSED")


if __name__ == "__main__":
    main()
