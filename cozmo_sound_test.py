"""Measures how much of the start of a sound Cozmo loses, using the USB mic. His wheels are never driven.

Run:  .venv\\Scripts\\python.exe cozmo_sound_test.py     (about a minute; keep the room quiet)

He plays 20 short beeps, each at its own pitch, in a few different situations. Beeps missing from the front are what he
loses. The mic's sound is only held in memory while it is measured, never saved.
"""

import math
import queue
import sys
import tempfile
import time
import wave
from pathlib import Path

import numpy as np
import pycozmo
from pycozmo.protocol_encoder import EnableCamera, ImageSendMode

import cozmo_listen as listen
from cozmo_say import HISS, VOLUME, WAKE_S, robot, talking_lock
from cozmo_test import on_cozmo_network

BEEPS = [900 + 110 * i for i in range(20)]  # Hz
BEEP_S = 0.1
OUT_RATE, MIC_RATE = 22050, listen.RATE


def beeps(hiss_s: float = 0.0) -> np.ndarray:
    t = np.arange(int(OUT_RATE * BEEP_S)) / OUT_RATE
    shape = np.minimum(1, np.minimum(t, t[::-1]) / 0.008)
    sound = np.concatenate([15000 * shape * np.sin(2 * math.pi * f * t) for f in BEEPS])
    sound = np.concatenate([np.zeros(int(OUT_RATE * hiss_s)), sound])
    if hiss_s:
        sound += np.random.default_rng(0).uniform(-HISS, HISS, len(sound))
    return sound.astype("<i2")


def strengths(heard: np.ndarray, before: np.ndarray) -> list[float]:
    """How clearly each beep came through: its loudest moment against the same pitch in the quiet beforehand."""
    size = int(MIC_RATE * 0.08)
    window, t = np.hanning(size), np.arange(size) / MIC_RATE

    def loudest(sound: np.ndarray, pitch: float, pick) -> float:
        wave_ = window * np.exp(-2j * math.pi * pitch * t)
        return pick([abs(np.dot(sound[i:i + size], wave_)) for i in range(0, len(sound) - size, size // 4)])

    return [float(loudest(heard, f, max) / (loudest(before, f, np.median) + 1.0)) for f in BEEPS]


def missing(levels: list[float]) -> tuple[int, int]:
    """Beeps lost from the front, and others lost later on."""
    enough = max(4.0, 0.12 * float(np.median(levels[8:])))
    there = [v > enough for v in levels]
    first = there.index(True) if any(there) else len(there)
    return first, there[first:].count(False)


def mic(audio: queue.Queue) -> np.ndarray:
    taken = [np.zeros(1, np.int16)]
    while not audio.empty():
        taken.append(audio.get_nowait())
    return np.concatenate(taken).astype(float)


def main() -> int:
    if not on_cozmo_network():
        print("FAIL: this PC is not on Cozmo's Wi-Fi.")
        return 2
    single = listen.only_listener()
    if single is None:
        return 3
    audio = queue.Queue()
    stream = listen.open_mic(audio)
    if stream is None:
        return 1
    try:
        with talking_lock(wait=5), robot() as cli, tempfile.TemporaryDirectory() as tmp:
            def play(name: str, quiet_s: float, hiss_s: float = 0.0, camera: bool = False, volume: bool = False) -> None:
                path = Path(tmp) / "beeps.wav"
                sound = beeps(hiss_s)
                with wave.open(str(path), "wb") as w:
                    w.setparams((1, 2, OUT_RATE, 0, "NONE", "not compressed"))
                    w.writeframes(sound.tobytes())
                time.sleep(quiet_s)
                before = mic(audio)[-MIC_RATE:]
                if volume:
                    cli.set_volume(VOLUME)
                cli.play_audio(str(path))
                end = time.monotonic() + len(sound) / OUT_RATE + 1.2
                while time.monotonic() < end:
                    if camera:
                        cli.conn.send(EnableCamera(image_send_mode=ImageSendMode.SingleShot))
                    time.sleep(0.3)
                levels = strengths(mic(audio), before)
                first, later = missing(levels)
                print(f"{name}: lost the first {first * BEEP_S:.1f} s, and {later} beeps after that   "
                      f"[{' '.join(f'{v:.0f}' for v in levels)}]", flush=True)

            cli.set_volume(VOLUME)
            time.sleep(1)
            play("Just connected", 1.0)
            play("After 6 s of quiet", 6.0)
            play("Straight after a sound", 1.0)
            play("Volume set at the same moment", 4.0, volume=True)
            play(f"With {WAKE_S} s of hiss first", 6.0, hiss_s=WAKE_S)
            play("With 1.5 s of hiss first", 6.0, hiss_s=1.5)
            play("While his camera is used", 6.0, camera=True)
            cli.enable_camera(False)
    except OSError:
        print("FAIL: Cozmo is busy. Press Q in the other script first.")
        return 3
    except pycozmo.exception.PyCozmoException as e:
        print(f"FAIL: {e}")
        return 1
    finally:
        stream.close()
        single.close()
    print("Done.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
