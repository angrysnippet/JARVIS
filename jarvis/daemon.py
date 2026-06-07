"""Voice daemon (Layer 1-3 + Layer 10 loop).

Always-listening pipeline:
    wake word -> record until silence -> STT -> Jarvis.ask -> TTS

Components are injected, so the loop is testable without audio hardware. A
text-simulation mode (`run_text`) drives the same handle_utterance path from
typed lines, which is how the wiring is verified offline.
"""
from __future__ import annotations

from typing import Callable, Iterable

from .core.audio import AudioConfig, EnergyVAD, Microphone
from .core.stt import STT
from .core.tts import get_tts
from .core.wake_word import WakeWordDetector


class VoiceDaemon:
    def __init__(self, jarvis, tts=None, mic=None, wake=None, stt=None, vad=None,
                 min_confidence: float = 0.6, speak_replies: bool = True,
                 on_event: Callable[[str, str], None] | None = None):
        self.jarvis = jarvis
        self.tts = tts
        self.mic = mic
        self.wake = wake
        self.stt = stt
        self.vad = vad
        self.min_confidence = min_confidence
        self.speak_replies = speak_replies
        self.on_event = on_event or (lambda kind, msg: None)
        self._stop = False

    # --- one turn (shared by voice + text modes) ---
    def handle_utterance(self, text: str) -> str:
        text = (text or "").strip()
        if not text:
            return ""
        self.on_event("heard", text)
        reply, mode = self.jarvis.ask(text)
        self.on_event("reply", reply)
        self.say(reply)
        return reply

    # --- voice helpers ---
    def say(self, text: str) -> None:
        """Speak a line aloud (and surface it as an event)."""
        if not text:
            return
        self.on_event("say", text)
        if self.speak_replies and self.tts is not None:
            self.tts.speak(text)

    def capture(self):
        """Record one utterance from the mic and transcribe it."""
        self.on_event("status", "listening... (speak now)")
        audio = self.mic.record_until_silence(self.vad or EnergyVAD())
        return self.stt.transcribe(audio)

    def greet_and_onboard(self, state=None) -> None:
        """Speak first: greet by voice, and on first run ask the user's name
        by voice and remember it. This is what makes the assistant feel alive."""
        name = state.get("user_name") if state else None
        if name:
            self.say(f"Hello {name}, Jarvis here. What can I do for you?")
            return
        # First run — ask their name by voice.
        self.say("Hello, I'm Jarvis. What's your name?")
        if not self.stt:
            return
        result = self.capture()
        heard = _extract_name(result.text)
        if heard:
            if state is not None:
                state.set("user_name", heard)
            self.say(f"Nice to meet you, {heard}. How can I help?")
        else:
            self.say("I didn't quite catch that, but I'm listening. Go ahead.")

    # --- push-to-talk mode (mic + STT, no wake word) ---
    def run_ptt(self, prompt_fn: Callable[[], bool] | None = None) -> None:
        """Record an utterance each time prompt_fn() returns True (e.g. the user
        pressed Enter). The most reliable hands-on way to talk to Jarvis."""
        if not all([self.mic, self.stt]):
            raise RuntimeError("push-to-talk needs mic + STT. See `jarvis doctor`.")
        prompt_fn = prompt_fn or (lambda: True)
        while not self._stop:
            if not prompt_fn():
                break
            result = self.capture()
            if not result.text:
                self.on_event("status", "didn't catch that")
                self.say("Sorry, I didn't catch that.")
                continue
            self.on_event("heard", f"{result.text} (conf {result.confidence:.2f})")
            self.handle_utterance(result.text)

    # --- text-simulation mode (no mic/STT) ---
    def run_text(self, lines: Iterable[str]) -> None:
        for line in lines:
            if line.strip().lower() in ("exit", "quit", "goodbye"):
                break
            self.handle_utterance(line)

    # --- full voice loop ---
    def run(self) -> None:
        if not all([self.mic, self.wake, self.stt]):
            raise RuntimeError(
                "voice loop needs mic, wake word, and STT. Install voice extras "
                "and check `jarvis doctor`."
            )
        self.on_event("status", "listening for wake word (say 'Hey Jarvis')")
        while not self._stop:
            self.wake.wait(self.mic)
            self.on_event("wake", "wake word fired")
            self.say("Yes?")
            result = self.capture()
            if not result.text:
                self.on_event("status", "no speech detected")
                continue
            if result.confidence < self.min_confidence:
                self.on_event("low_confidence", result.text)
                self.say(f"Did you say: {result.text}?")
            self.handle_utterance(result.text)

    def stop(self) -> None:
        self._stop = True


# Words that are clearly not a name (greetings, fillers, the wake word, etc.).
_NOT_A_NAME = {
    "hello", "hi", "hey", "yo", "yes", "yeah", "yep", "no", "nope", "ok", "okay",
    "um", "uh", "erm", "hmm", "jarvis", "what", "test", "testing", "nothing",
    "name", "my", "the", "a", "is", "thanks", "thank", "please", "sorry",
}


def _extract_name(text: str) -> str:
    """Pull a name out of an STT'd answer like 'my name is Aditya' or 'I'm Aditya'.

    Filters out greetings/fillers and de-duplicates repeats ('hello hello'), so
    we never store a non-name as the user's name."""
    import re
    t = (text or "").strip().rstrip(".!?")
    t = re.sub(r"^(?:my name is|my name's|i am|i'm|it's|this is|call me)\s+",
               "", t, flags=re.I)
    words = re.findall(r"[A-Za-z]+", t)

    # Drop filler words, then de-duplicate consecutive repeats.
    keep: list[str] = []
    for w in words:
        if w.lower() in _NOT_A_NAME:
            continue
        if keep and keep[-1].lower() == w.lower():
            continue
        keep.append(w)
    keep = keep[:2]  # first one or two real tokens
    if not keep:
        return ""
    return " ".join(w.capitalize() for w in keep)


def build_voice_daemon(jarvis, config, speak_replies: bool = True,
                       on_event=None) -> VoiceDaemon:
    """Construct a daemon with real components from config (lazy — heavy deps
    only load when the loop actually runs)."""
    v = lambda *k, d=None: config.get("voice", *k, default=d)
    audio_cfg = AudioConfig(
        sample_rate=v("sample_rate", d=16000),
        silence_ms=v("silence_ms", d=2000),
        min_utterance_s=v("min_utterance_s", d=2.5),
        max_utterance_s=v("max_utterance_s", d=30.0),
    )
    return VoiceDaemon(
        jarvis=jarvis,
        tts=get_tts(config),
        mic=Microphone(audio_cfg),
        wake=WakeWordDetector(
            model=v("wake_word", "model", d="hey_jarvis"),
            threshold=v("wake_word", "threshold", d=0.6),
        ),
        stt=STT(model_size=v("stt", "model", d="small"),
                device=v("stt", "device", d="cpu"),
                compute_type=v("stt", "compute_type", d="int8")),
        vad=EnergyVAD(threshold=v("vad_threshold", d=0.005)),
        min_confidence=v("stt", "min_confidence", d=0.6),
        speak_replies=speak_replies,
        on_event=on_event,
    )
