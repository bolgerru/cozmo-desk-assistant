"""Makes samples of different voice settings in voice_samples/, and measures how lively each is. Plays nothing.

Liveliness is how much the pitch moves about, in semitones: flat reading is about 2, lively talk 3 to 5. It is only a guide. The owner's ear decides.
"""

import sys
import time
import wave
from pathlib import Path

import numpy as np

import cozmo_say

OUT = Path(__file__).resolve().parent / "voice_samples"
LINES = ("Got it! Two blocks, one stack, and nobody had to help me.",
         "Hmm. That block has moved. Was that you, or do I need to have a word with it?",
         "You've got a lecture at ten, and it's raining, so I'd leave a bit early.")


def pitch(pcm: np.ndarray, rate: int) -> np.ndarray:
    """The pitch in Hz of each voiced 40 ms, by autocorrelation."""
    size, hop, found = int(rate * 0.04), int(rate * 0.01), []
    loud = np.abs(pcm).max() * 0.08
    low, high = int(rate / 280), int(rate / 65)
    for i in range(0, len(pcm) - size, hop):
        part = pcm[i:i + size] - pcm[i:i + size].mean()
        if np.sqrt((part ** 2).mean()) < loud:
            continue
        full = np.fft.irfft(np.abs(np.fft.rfft(part, 2 * size)) ** 2)[:size]
        if full[0] <= 0:
            continue
        full = full / full[0]
        at = low + int(np.argmax(full[low:high]))
        if full[at] > 0.45:
            found.append(rate / at)
    return np.array(found)


def lively(pcm: np.ndarray, rate: int) -> tuple[float, float]:
    """(typical pitch in Hz, spread in semitones), leaving out the odd wild reading."""
    f = pitch(pcm, rate)
    if len(f) < 10:
        return 0.0, 0.0
    tones = 12 * np.log2(f / np.median(f))
    tones = tones[np.abs(tones) < 9]
    return float(np.median(f)), float(np.percentile(tones, 90) - np.percentile(tones, 10))


def main() -> None:
    from piper_tts import SynthesisConfig
    OUT.mkdir(exist_ok=True)
    voice = cozmo_say.natural_voice()
    print(f"{'setting':28} pitch  moves  secs  made in")
    for noise, width, length in ((0.5, 0.333, 1.0), (0.667, 0.8, 1.0), (0.8, 0.8, 1.0), (0.9, 0.9, 0.97), (1.0, 1.0, 0.97), (1.2, 1.0, 0.97)):
        rows, whole = [], []
        for go in range(3):  # it varies from one go to the next
            for line in LINES:
                began = time.monotonic()
                chunks = list(voice.synthesize(line, SynthesisConfig(noise_scale=noise, noise_w_scale=width, length_scale=length)))
                took = time.monotonic() - began
                pcm = np.concatenate([c.audio_int16_array for c in chunks]).astype(float)
                rate = chunks[0].sample_rate
                rows.append((*lively(pcm, rate), len(pcm) / rate, took))
                if go == 0:
                    whole += [pcm, np.zeros(rate // 2)]
        mean = np.mean(rows, axis=0)
        name = f"alan noise {noise} width {width}"
        print(f"{name:28} {mean[0]:4.0f} {mean[1]:6.2f} {mean[2]:5.1f} {mean[3]:7.2f}")
        with wave.open(str(OUT / f"alan_{noise}_{width}.wav"), "wb") as w:
            w.setnchannels(1), w.setsampwidth(2), w.setframerate(rate)
            w.writeframes(np.concatenate(whole).astype("<i2").tobytes())


if __name__ == "__main__":
    sys.exit(main())
