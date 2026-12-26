"""Hearing his name: "Jarvis" by itself (the owner asked), and still "Hey Jarvis".

"Hey Jarvis" is openWakeWord's own model, which caught plain "Jarvis" 4 times in 112. So "Jarvis" has a small one of its own, models/wake/jarvis.npz,
trained here on Kokoro's voices saying it and on 7 hours of other speech, noise and music (openWakeWord's public set). No recording of anybody
in the room was used. Both listen to the same features, so the second costs almost nothing.

On made-up voices it had never heard: 32 of 32 in a quiet room and 31 to 32 of 32 with his motors running. By itself it is wrong about once in
two hours of other talk, and for sentences that sound like his name 1 time in 6, so what Whisper wrote is checked for it as well.
"""

import re
from pathlib import Path

import numpy as np
from openwakeword.model import Model

WAKE = Path(__file__).resolve().parent / "models" / "wake"
HEY = "hey_jarvis_v0.1"
SURE = 0.85  # a score from which it was very like his name
DOUBT = 0.03  # from here he checks the words, about 80 times in an hour of steady talk. The owner's real voice scored 0.36 and 0.32 when he was missed
FRAMES = 16  # 80 ms each: how much both models look at
# How Whisper writes his name, with any "hey" before it
NAME = re.compile(r"(?:\b(?:hey|hi|okay|ok|yo|so)\W+)?\b(?:jar\W?v[aeiu]s|j[aeo]r?v[aeiou]s|(?:t|d|ch|sh)r?ar?v[iu]s|jarv|jarvey)(?:'s)?\b\W*", re.IGNORECASE)


class Wake:
    """Used just as openWakeWord's Model is: predict() a block at a time, and reset()."""

    maybe = 0.0  # how sure it was of the last block, before "power": from DOUBT it's worth checking the words

    def __init__(self):
        self.model = Model(wakeword_models=[str(WAKE / f"{HEY}.onnx")], inference_framework="onnx",
                           melspec_model_path=str(WAKE / "melspectrogram.onnx"), embedding_model_path=str(WAKE / "embedding_model.onnx"))
        self.own = None
        try:
            with np.load(WAKE / "jarvis.npz", allow_pickle=False) as kept:
                self.own = {k: kept[k] for k in kept.files}
        except OSError:
            print('He only knows "Hey Jarvis": models/wake/jarvis.npz is missing.', flush=True)

    def reset(self) -> None:
        self.model.reset()

    def predict(self, block) -> dict:
        got = {"hey": float(max(self.model.predict(block).values()))}
        self.maybe = got["hey"]
        if self.own and len(self.model.prediction_buffer[HEY]) > 5:  # just after a reset there's only made-up noise to go by
            got["name"] = self.score(self.model.preprocessor.get_features(FRAMES))
        return got

    def score(self, features) -> float:
        """How sure it is, on the same scale as the other: 0.5 is enough while he is quiet, and 0.2 while he talks."""
        own = self.own
        x = (features.reshape(1, -1) - own["mu"]) / own["sd"]
        x = np.maximum(x @ own["W0"] + own["B0"], 0)
        x = np.maximum(x @ own["W1"] + own["B1"], 0)
        p = 1 / (1 + np.exp(-float((x @ own["W2"] + own["B2"])[0, 0])))
        self.maybe = max(self.maybe, p)
        return p ** float(own["power"])


def called(text: str) -> bool:
    """Whether his name is in it."""
    return bool(NAME.search(text))


def after_name(text: str, sure: bool, hey: bool = False) -> str | None:
    """What was said after his name, when the sound of the name was kept too. "Jarvis" if that was all.
    None if his name isn't in it: then it was some other talk that sounded like it (of 120 sound-alikes only "Travis" gets past this).
    sure: the sound was very like it. Then a few words that start with J will do, as his name alone is written "Java" or "Job is" 1 time in 8.
    hey: it was "Hey Jarvis", which hardly anything else sounds like, so it counts whatever was written."""
    found = NAME.search(text) or sure and len(text.split()) <= 4 and re.match(r"\W*(?:hey\W+)?j\w*(?:\W+(?:is|a|as|us)\b)*\W*", text, re.IGNORECASE)
    if found and found.start() < 90:  # up to 4 s may come before it, his own voice included
        rest = text[found.end():].strip()
        return rest[:1].upper() + rest[1:] if re.search(r"\w", rest) else "Jarvis"
    return text if hey else None
