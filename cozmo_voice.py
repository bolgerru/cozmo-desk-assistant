"""Cozmo's livelier voice: Kokoro, a free model that runs on this PC. Nothing is sent online.

The sounds of each word come from espeak-ng, which came with Piper, and the speech from models/kokoro (kokoro-v1.0.onnx and voices-v1.0.bin from
github.com/thewh1teagle/kokoro-onnx, config.json from huggingface.co/hexgrad/Kokoro-82M, downloaded with the owner's OK).
cozmo_say.py uses it when voice.json says so, and falls back to Piper if anything goes wrong.

Run:  .venv\\Scripts\\python.exe cozmo_voice.py          makes samples in voice_samples/ and times them. Plays nothing
      .venv\\Scripts\\python.exe cozmo_voice.py --use bm_george     makes that his voice (--use piper goes back)
"""

import argparse
import json
import re
import sys
import time
import wave
from functools import cache
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
MODELS = HERE / "models" / "kokoro"
CHOICE = HERE / "voice.json"
RATE = 24000  # what the model makes
COZMO_RATE = 22050  # what he plays
MOST = 500  # sounds in one go; the model takes 510
BRITISH = ("bm_george", "bm_fable", "bm_lewis", "bm_daniel")
# espeak-ng's way of writing British sounds, turned into the one Kokoro learned
SOUNDS = (("aɪ", "I"), ("aʊ", "W"), ("dʒ", "ʤ"), ("eɪ", "A"), ("tʃ", "ʧ"), ("ɔɪ", "Y"), ("əʊ", "Q"), ("eə", "ɛː"), ("iə", "ɪə"),
          ("æ", "a"), ("ɚ", "əɹ"), ("r", "ɹ"), ("x", "k"), ("ç", "k"), ("ɐ", "ə"), ("ʔ", "t"), ("ɬ", "l"))


@cache
def model():
    import onnxruntime
    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = 6  # one for each real core: 12 is no quicker, and starves his camera
    options.log_severity_level = 3
    session = onnxruntime.InferenceSession(str(MODELS / "kokoro-v1.0.onnx"), options, providers=["CPUExecutionProvider"])
    vocab = json.loads((MODELS / "config.json").read_text(encoding="utf-8"))["vocab"]
    return session, vocab, [i.name for i in session.get_inputs()]


@cache
def style(name: str) -> np.ndarray:
    """A voice, or a mix such as "bm_george*0.6+bm_fable*0.4"."""
    with np.load(MODELS / "voices-v1.0.bin", allow_pickle=False) as voices:
        parts = [p.partition("*") for p in name.split("+")]
        return sum(voices[n.strip()] * float(share or 1) for n, _, share in parts).astype(np.float32)


@cache
def speller():
    from piper_tts.phonemize_espeak import EspeakPhonemizer
    return EspeakPhonemizer()


def sounds(text: str) -> list[str]:
    """Each sentence as Kokoro's sounds."""
    out = []
    for sentence in speller().phonemize("en-gb-x-rp", text):
        line = "".join(sentence)
        for old, new in SOUNDS:
            line = line.replace(old, new)
        line = re.sub(r"(?<=[^\W\d_])ɪ(?=[\s.,!?;:]|$)", "i", line)  # "nobody" ends in ee nowadays, not i
        out.append(line)
    return out


def say_sounds(line: str, voice: str, speed: float = 1.0) -> np.ndarray:
    """One sentence of sounds as speech at COZMO_RATE, from -1 to 1."""
    from scipy.signal import resample_poly
    session, vocab, names = model()
    ids, said = [vocab[c] for c in line if c in vocab], []
    if not any(c.isalpha() for c in line):
        return np.zeros(0)
    for i in range(0, len(ids), MOST):
        part = ids[i:i + MOST]
        pace = np.array([speed], dtype=np.int32 if "int" in session.get_inputs()[names.index("speed")].type else np.float32)
        feed = {names[0]: np.array([[0, *part, 0]], dtype=np.int64), "style": style(voice)[len(part) - 1].reshape(1, 256), "speed": pace}
        said.append(np.asarray(session.run(None, feed)[0]).ravel())
    return resample_poly(np.concatenate(said), 147, 160)


def say(text: str, voice: str = "bm_george", speed: float = 1.0) -> np.ndarray:
    """Everything in one go."""
    parts = [say_sounds(line, voice, speed) for line in sounds(text)]
    return np.concatenate(parts) if parts else np.zeros(0)


def chosen() -> dict | None:
    """The voice picked with --use, or None for Piper."""
    try:
        pick = json.loads(CHOICE.read_text(encoding="utf-8"))
        return pick if pick.get("voice") and (MODELS / "kokoro-v1.0.onnx").exists() else None
    except (OSError, ValueError, AttributeError):
        return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--use", help="make this his voice, or 'piper' to go back")
    parser.add_argument("--speed", type=float, default=1.0)
    args = parser.parse_args()
    if args.use:
        if args.use != "piper":
            style(args.use)  # stops here if there's no such voice
        CHOICE.write_text(json.dumps({"voice": None if args.use == "piper" else args.use, "speed": args.speed}), encoding="utf-8")
        print(f"His voice is now {args.use}.")
        return 0
    from voice_test import LINES, OUT, lively
    OUT.mkdir(exist_ok=True)
    began = time.monotonic()
    say("Ready.")
    print(f"loaded in {time.monotonic() - began:.1f} s")
    print(f"{'voice':34} pitch  moves  secs  made in")
    for name in (*BRITISH, "bm_george*0.5+bm_fable*0.5", "bm_fable*0.6+bm_lewis*0.4"):
        rows, whole = [], []
        for line in LINES:
            began = time.monotonic()
            pcm = say(line, name, args.speed)
            rows.append((*lively(pcm, COZMO_RATE), len(pcm) / COZMO_RATE, time.monotonic() - began))
            whole += [pcm, np.zeros(COZMO_RATE // 2)]
        mean = np.mean(rows, axis=0)
        print(f"{name:34} {mean[0]:4.0f} {mean[1]:6.2f} {mean[2]:5.1f} {mean[3]:7.2f}", flush=True)
        whole = np.concatenate(whole)
        with wave.open(str(OUT / f"{name.replace('*', '').replace('+', '_')}.wav"), "wb") as w:
            w.setnchannels(1), w.setsampwidth(2), w.setframerate(COZMO_RATE)
            w.writeframes((whole / np.abs(whole).max() * 29000).astype("<i2").tobytes())
    return 0


if __name__ == "__main__":
    sys.exit(main())
